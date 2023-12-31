"""Insurance: policies, premium instalments, endorsements, claims."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import insurance, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    return conn


def liability(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": "pl1",
        "venue_code": "GRAND",
        "kind": "public_liability",
        "insurer": "Stage Mutual",
        "broker": "Curtain Brokers",
        "starts_on": "2026-01-01",
        "ends_on": "2026-12-31",
        "sum_insured_cents": 10_000_000,
        "excess_cents": 50_000,
        "premium_cents": 365_000,
        "instalment_count": 10,
    }
    values.update(overrides)
    return insurance.create_policy(conn, ACTOR, **values)  # type: ignore[arg-type]


def bound(conn: sqlite3.Connection, number: str = "SM-PL-001", **overrides: object) -> dict:
    policy = liability(conn, **overrides)
    first = insurance.list_instalments(conn, str(policy["code"]))[0]
    insurance.pay_premium(
        conn,
        ACTOR,
        str(policy["code"]),
        amount_cents=int(first["amount_cents"]),
        paid_on="2025-12-20",
        reference="DEP-1",
    )
    return insurance.bind_policy(
        conn, ACTOR, str(policy["code"]), on="2025-12-21", policy_number=number
    )


def paid_in_full(conn: sqlite3.Connection, code: str = "PL1") -> dict:
    policy = insurance.get_policy(conn, code)
    if int(policy["premium_outstanding_cents"]):
        insurance.pay_premium(
            conn,
            ACTOR,
            code,
            amount_cents=int(policy["premium_outstanding_cents"]),
            paid_on="2026-01-15",
            reference="PREM-FULL",
        )
    return insurance.get_policy(conn, code)


def claim(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": "cl1",
        "incident_on": "2026-03-10",
        "notified_on": "2026-03-12",
        "claimant": "A. Patron",
        "description": "Tripped on the aisle step",
        "estimated_cents": 1_200_000,
    }
    values.update(overrides)
    return insurance.notify_claim(conn, ACTOR, "PL1", **values)  # type: ignore[arg-type]


def reserved_claim(conn: sqlite3.Connection, reserve_cents: int = 1_000_000) -> dict:
    claim(conn)
    insurance.investigate_claim(conn, ACTOR, "CL1", on="2026-03-15")
    return insurance.set_reserve(
        conn, ACTOR, "CL1", reserve_cents=reserve_cents, on="2026-03-20", reason="Adjuster"
    )


def test_quote_bind_and_first_instalment_gate(house: sqlite3.Connection) -> None:
    policy = liability(house)
    assert policy["status"] == "quoted"
    assert policy["premium_outstanding_cents"] == 365_000
    with pytest.raises(ConflictError):  # code is taken
        liability(house)
    with pytest.raises(StateError):  # first instalment unpaid
        insurance.bind_policy(house, ACTOR, "PL1", on="2025-12-21", policy_number="SM-PL-001")
    part = insurance.pay_premium(house, ACTOR, "PL1", amount_cents=20_000, paid_on="2025-12-20")
    assert part["premium_outstanding_cents"] == 345_000
    with pytest.raises(StateError):  # still short of the 36,500 first instalment
        insurance.bind_policy(house, ACTOR, "PL1", on="2025-12-21", policy_number="SM-PL-001")
    insurance.pay_premium(house, ACTOR, "PL1", amount_cents=16_500, paid_on="2025-12-20")
    with pytest.raises(ValidationError):  # a policy number is required
        insurance.bind_policy(house, ACTOR, "PL1", on="2025-12-21")
    live = insurance.bind_policy(house, ACTOR, "PL1", on="2025-12-21", policy_number="SM-PL-001")
    assert live["status"] == "active"
    assert live["bound_on"] == "2025-12-21"
    with pytest.raises(StateError):  # already bound
        insurance.bind_policy(house, ACTOR, "PL1", on="2025-12-22", policy_number="X-1")
    with pytest.raises(ValidationError):  # never overpay the premium
        insurance.pay_premium(house, ACTOR, "PL1", amount_cents=328_501, paid_on="2026-01-02")


def test_create_validation(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # unknown kind
        liability(house, code="x1", kind="flood")
    with pytest.raises(NotFoundError):  # unknown venue
        liability(house, code="x2", venue_code="NOWHERE")
    with pytest.raises(ValidationError):  # end before start
        liability(house, code="x3", ends_on="2025-12-31")
    with pytest.raises(ValidationError):  # excess above the sum insured
        liability(house, code="x4", excess_cents=10_000_001)
    with pytest.raises(ValidationError):  # schedule runs past a short period
        liability(
            house,
            code="x5",
            starts_on="2026-01-01",
            ends_on="2026-03-31",
            instalment_count=12,
        )
    org = liability(house, code="org1", venue_code=None, kind="cyber")
    assert org["venue_code"] is None
    assert [row["code"] for row in insurance.list_policies(house, organisation_wide=True)] == [
        "ORG1"
    ]
    with pytest.raises(NotFoundError):
        insurance.get_policy(house, "NOPE")
    with pytest.raises(ValidationError):  # venue and organisation-wide together
        insurance.list_policies(house, venue_code="GRAND", organisation_wide=True)


def test_instalment_split_and_allocation(house: sqlite3.Connection) -> None:
    liability(
        house,
        code="split1",
        kind="property",
        premium_cents=100_001,
        instalment_count=3,
    )
    rows = insurance.list_instalments(house, "SPLIT1")
    assert [row["amount_cents"] for row in rows] == [33_334, 33_334, 33_333]
    assert [row["due_on"] for row in rows] == ["2026-01-01", "2026-02-01", "2026-03-01"]
    insurance.pay_premium(house, ACTOR, "SPLIT1", amount_cents=40_000, paid_on="2026-01-01")
    rows = insurance.list_instalments(house, "SPLIT1", on="2026-02-15")
    assert [row["paid_cents"] for row in rows] == [33_334, 6_666, 0]
    assert [row["outstanding_cents"] for row in rows] == [0, 26_668, 33_333]
    assert [row["overdue"] for row in rows] == [False, True, False]
    overdue = insurance.list_instalments(house, "SPLIT1", on="2026-02-15", overdue_only=True)
    assert [row["sequence"] for row in overdue] == [2]
    # Month-end starts clamp: 31 January plus one month is 28 February.
    liability(
        house,
        code="clamp1",
        kind="equipment",
        starts_on="2026-01-31",
        premium_cents=30_000,
        instalment_count=3,
    )
    dues = [row["due_on"] for row in insurance.list_instalments(house, "CLAMP1")]
    assert dues == ["2026-01-31", "2026-02-28", "2026-03-31"]


def test_overlap_rules(house: sqlite3.Connection) -> None:
    bound(house)
    rival = liability(house, code="pl2", premium_cents=10_000, instalment_count=1)
    insurance.pay_premium(house, ACTOR, "PL2", amount_cents=10_000, paid_on="2026-05-01")
    with pytest.raises(ConflictError):  # same venue, kind and period
        insurance.bind_policy(house, ACTOR, "PL2", on="2026-05-02", policy_number="SM-2")
    # An organisation-wide policy overlaps the venue policy too.
    liability(
        house,
        code="orgpl",
        venue_code=None,
        premium_cents=10_000,
        instalment_count=1,
    )
    insurance.pay_premium(house, ACTOR, "ORGPL", amount_cents=10_000, paid_on="2026-05-01")
    with pytest.raises(ConflictError):
        insurance.bind_policy(house, ACTOR, "ORGPL", on="2026-05-02", policy_number="SM-3")
    # Another venue may hold the same kind over the same period.
    venues.add_venue(house, ACTOR, code="studio", name="Studio Theatre")
    liability(
        house,
        code="pl3",
        venue_code="STUDIO",
        premium_cents=10_000,
        instalment_count=1,
    )
    insurance.pay_premium(house, ACTOR, "PL3", amount_cents=10_000, paid_on="2026-05-01")
    assert (
        insurance.bind_policy(house, ACTOR, "PL3", on="2026-05-02", policy_number="SM-4")["status"]
        == "active"
    )
    # Policy numbers are unique per insurer.
    liability(house, code="pl4", kind="property", premium_cents=10_000, instalment_count=1)
    insurance.pay_premium(house, ACTOR, "PL4", amount_cents=10_000, paid_on="2026-05-01")
    with pytest.raises(ConflictError):
        insurance.bind_policy(house, ACTOR, "PL4", on="2026-05-02", policy_number="SM-PL-001")
    assert rival["status"] == "quoted"


def test_decline_makes_deposit_refundable(house: sqlite3.Connection) -> None:
    liability(house, premium_cents=10_000, instalment_count=1)
    insurance.pay_premium(house, ACTOR, "PL1", amount_cents=4_000, paid_on="2025-12-20")
    declined = insurance.decline_policy(
        house, ACTOR, "PL1", on="2025-12-22", note="Terms not accepted"
    )
    assert declined["premium_outstanding_cents"] == 0
    assert declined["premium_refundable_cents"] == 4_000
    with pytest.raises(StateError):  # no premium on a declined quote
        insurance.pay_premium(house, ACTOR, "PL1", amount_cents=1, paid_on="2025-12-23")
    with pytest.raises(ValidationError):  # never refund beyond the deposit
        insurance.refund_premium(house, ACTOR, "PL1", amount_cents=4_001, paid_on="2025-12-23")
    entry = insurance.refund_premium(house, ACTOR, "PL1", amount_cents=4_000, paid_on="2025-12-23")
    assert entry["premium_refundable_cents"] == 0
    with pytest.raises(StateError):
        insurance.decline_policy(house, ACTOR, "PL1", on="2025-12-24", note="Again")


def test_endorsement_pro_rata_additional_premium(house: sqlite3.Connection) -> None:
    bound(house)
    paid_in_full(house)
    # 2 July to 31 December is 183 of 365 days: half the annual delta.
    endorsement = insurance.endorse_policy(
        house,
        ACTOR,
        "PL1",
        effective_on="2026-07-02",
        description="Added pyrotechnics cover",
        annual_premium_delta_cents=36_500,
        new_sum_insured_cents=20_000_000,
    )
    assert endorsement["adjustment_cents"] == 18_300
    assert endorsement["premium_cents"] == 383_300
    assert endorsement["premium_outstanding_cents"] == 18_300
    rows = insurance.list_instalments(house, "PL1")
    extra = [row for row in rows if row["kind"] == "endorsement"]
    assert len(extra) == 1
    assert extra[0]["due_on"] == "2026-07-02"
    assert extra[0]["amount_cents"] == 18_300
    policy = insurance.get_policy(house, "PL1")
    assert policy["sum_insured_cents"] == 20_000_000
    assert policy["original_premium_cents"] == 365_000
    with pytest.raises(ValidationError):  # no change is not an endorsement
        insurance.endorse_policy(
            house, ACTOR, "PL1", effective_on="2026-08-01", description="Nothing"
        )
    with pytest.raises(ValidationError):  # outside the period
        insurance.endorse_policy(
            house,
            ACTOR,
            "PL1",
            effective_on="2027-01-05",
            description="Too late",
            annual_premium_delta_cents=1_000,
        )
    listed = insurance.list_endorsements(house, "PL1")
    assert [row["adjustment_cents"] for row in listed] == [18_300]


def test_endorsement_credit_shrinks_latest_instalments(house: sqlite3.Connection) -> None:
    bound(house)  # only the first 36,500 instalment is paid
    endorsement = insurance.endorse_policy(
        house,
        ACTOR,
        "PL1",
        effective_on="2026-07-02",
        description="Removed late-night extension",
        annual_premium_delta_cents=-36_500,
        new_excess_cents=25_000,
    )
    assert endorsement["adjustment_cents"] == -18_300
    assert endorsement["premium_cents"] == 346_700
    rows = insurance.list_instalments(house, "PL1")
    # The 18,300 credit comes off the last (October) instalment.
    assert rows[-1]["amount_cents"] == 36_500 - 18_300
    assert rows[0]["amount_cents"] == 36_500
    assert sum(int(row["amount_cents"]) for row in rows) == 346_700
    assert insurance.get_policy(house, "PL1")["excess_cents"] == 25_000
    # A credit larger than the unpaid schedule becomes refundable.
    paid_in_full(house)
    big = insurance.endorse_policy(
        house,
        ACTOR,
        "PL1",
        effective_on="2026-07-02",
        description="Venue dark for refurbishment",
        annual_premium_delta_cents=-73_000,
    )
    assert big["adjustment_cents"] == -36_600
    assert big["premium_refundable_cents"] == 36_600
    insurance.refund_premium(house, ACTOR, "PL1", amount_cents=36_600, paid_on="2026-07-10")
    assert insurance.get_policy(house, "PL1")["premium_refundable_cents"] == 0


def test_endorsement_cannot_cut_sum_below_claims(house: sqlite3.Connection) -> None:
    bound(house)
    reserved_claim(house, reserve_cents=1_000_000)
    with pytest.raises(ValidationError):
        insurance.endorse_policy(
            house,
            ACTOR,
            "PL1",
            effective_on="2026-04-01",
            description="Cut the limit",
            new_sum_insured_cents=999_999,
        )
    ok = insurance.endorse_policy(
        house,
        ACTOR,
        "PL1",
        effective_on="2026-04-01",
        description="Cut the limit to the reserve",
        new_sum_insured_cents=1_000_000,
    )
    assert ok["new_sum_insured_cents"] == 1_000_000


def test_cancellation_insurer_pro_rata(house: sqlite3.Connection) -> None:
    bound(house)
    paid_in_full(house)
    cancelled = insurance.cancel_policy(
        house, ACTOR, "PL1", on="2026-07-02", kind="insurer", note="Insurer withdrew"
    )
    # Covered 1 January to 1 July (182 days); 183 days unearned.
    assert cancelled["earned_premium_cents"] == 182_000
    assert cancelled["premium_refundable_cents"] == 183_000
    assert cancelled["premium_outstanding_cents"] == 0
    rows = insurance.list_instalments(house, "PL1")
    assert all(row["status"] == "void" for row in rows if row["due_on"] >= "2026-07-02")
    with pytest.raises(StateError):  # already cancelled
        insurance.cancel_policy(house, ACTOR, "PL1", on="2026-07-03", kind="insurer", note="Again")
    gate = insurance.cover_gate(house, "GRAND", on="2026-07-01", kind="public_liability")
    assert gate["covered"] is True  # cover ran to the day before cancellation
    gate = insurance.cover_gate(house, "GRAND", on="2026-07-02", kind="public_liability")
    assert gate["covered"] is False


def test_cancellation_insured_short_rate_and_cooling_off(
    house: sqlite3.Connection,
) -> None:
    bound(house)
    paid_in_full(house)
    cancelled = insurance.cancel_policy(
        house, ACTOR, "PL1", on="2026-07-02", kind="insured", note="Moved insurer"
    )
    # Pro-rata 182,000 plus a tenth of the 183,000 unearned.
    assert cancelled["earned_premium_cents"] == 200_300
    assert cancelled["premium_refundable_cents"] == 164_700

    bound(house, number="SM-PL-009", code="pl9", kind="property")
    paid_in_full(house, "PL9")
    cooled = insurance.cancel_policy(
        house, ACTOR, "PL9", on="2026-01-10", kind="insured", note="Changed mind"
    )
    assert cooled["earned_premium_cents"] == 0
    assert cooled["premium_refundable_cents"] == 365_000


def test_cooling_off_void_once_a_claim_is_made(house: sqlite3.Connection) -> None:
    bound(house)
    paid_in_full(house)
    claim(house, incident_on="2026-01-05", notified_on="2026-01-06")
    cancelled = insurance.cancel_policy(
        house, ACTOR, "PL1", on="2026-01-10", kind="insured", note="Changed mind"
    )
    # Nine days covered, short-rate on the unearned remainder.
    unearned = (365_000 * 356 * 2 + 365) // 730
    assert cancelled["earned_premium_cents"] == 365_000 - unearned + (unearned * 2 + 10) // 20


def test_lapse_for_non_payment(house: sqlite3.Connection) -> None:
    bound(house, premium_cents=120_000, instalment_count=12)
    with pytest.raises(StateError):  # February instalment not yet 14 days overdue
        insurance.lapse_policy(house, ACTOR, "PL1", on="2026-02-10", note="Unpaid")
    lapsed = insurance.lapse_policy(house, ACTOR, "PL1", on="2026-03-01", note="Unpaid")
    assert lapsed["status"] == "lapsed"
    # Earned 1 January to 28 February: 59 of 365 days on 120,000.
    assert lapsed["earned_premium_cents"] == 19_397
    assert lapsed["premium_outstanding_cents"] == 19_397 - 10_000
    # Earned premium still unpaid remains payable after lapse.
    insurance.pay_premium(house, ACTOR, "PL1", amount_cents=9_397, paid_on="2026-03-05")
    assert insurance.get_policy(house, "PL1")["premium_outstanding_cents"] == 0
    with pytest.raises(StateError):  # an incident after lapse is not covered
        claim(house, incident_on="2026-03-02", notified_on="2026-03-03")
    covered = claim(house, incident_on="2026-02-28", notified_on="2026-03-03")
    assert covered["status"] == "notified"


def test_expire_and_renew(house: sqlite3.Connection) -> None:
    bound(house)
    paid_in_full(house)
    with pytest.raises(ValidationError):  # still in its period
        insurance.expire_policy(house, ACTOR, "PL1", on="2026-12-31")
    with pytest.raises(ValidationError):  # renewal must start after the term
        insurance.renew_policy(
            house,
            ACTOR,
            "PL1",
            new_code="pl27",
            starts_on="2026-12-15",
            ends_on="2027-12-14",
            premium_cents=380_000,
        )
    renewal = insurance.renew_policy(
        house,
        ACTOR,
        "PL1",
        new_code="pl27",
        starts_on="2027-01-01",
        ends_on="2027-12-31",
        premium_cents=380_000,
        instalment_count=10,
    )
    assert renewal["status"] == "quoted"
    assert renewal["renewed_from_code"] == "PL1"
    assert renewal["sum_insured_cents"] == 10_000_000  # carried over
    assert renewal["excess_cents"] == 50_000
    horizon = insurance.expiry_report(house, on="2026-11-01", within_days=90)
    assert [(row["code"], row["days_left"], row["renewal_pending"]) for row in horizon] == [
        ("PL1", 60, True)
    ]
    insurance.pay_premium(house, ACTOR, "PL27", amount_cents=38_000, paid_on="2026-12-20")
    insurance.bind_policy(house, ACTOR, "PL27", on="2026-12-21", policy_number="SM-PL-002")
    assert insurance.get_policy(house, "PL1")["status"] == "renewed"
    gate = insurance.cover_gate(house, "GRAND", on="2027-06-01", kind="public_liability")
    assert gate["covered"] is True
    assert gate["policy_code"] == "PL27"
    expired = insurance.expire_policy(house, ACTOR, "PL27", on="2028-01-02")
    assert expired["status"] == "expired"


def test_claim_notification_rules(house: sqlite3.Connection) -> None:
    bound(house)
    with pytest.raises(StateError):  # incident before the period
        claim(house, code="early", incident_on="2025-12-31", notified_on="2026-01-05")
    with pytest.raises(StateError):  # incident after the period
        claim(house, code="late-incident", incident_on="2027-01-01", notified_on="2027-01-02")
    with pytest.raises(ValidationError):  # notified before the incident
        claim(house, code="impossible", notified_on="2026-03-09")
    # Deadline is incident + 30 days = 9 April.
    on_time = claim(house, notified_on="2026-04-09")
    assert on_time["notification_deadline_on"] == "2026-04-09"
    assert on_time["late_notification"] is False
    assert on_time["excess_cents"] == 50_000  # snapshotted from the policy
    with pytest.raises(ValidationError):  # late without a reason
        claim(house, code="cl2", notified_on="2026-04-10")
    late = claim(
        house,
        code="cl2",
        notified_on="2026-04-10",
        late_reason="Claimant wrote to the wrong address",
    )
    assert late["late_notification"] is True
    with pytest.raises(ConflictError):
        claim(house)
    with pytest.raises(ValidationError):  # venue does not match the policy
        venues.add_venue(house, ACTOR, code="studio", name="Studio")
        claim(house, code="cl3", venue_code="STUDIO")


def test_claim_under_quoted_policy_refused(house: sqlite3.Connection) -> None:
    liability(house)
    with pytest.raises(StateError):
        claim(house)


def test_reserve_settlement_and_excess_once(house: sqlite3.Connection) -> None:
    bound(house)
    claim(house)
    with pytest.raises(StateError):  # reserve before investigation
        insurance.set_reserve(
            house, ACTOR, "CL1", reserve_cents=1_000_000, on="2026-03-15", reason="Early"
        )
    insurance.investigate_claim(house, ACTOR, "CL1", on="2026-03-15")
    with pytest.raises(ValidationError):  # above sum insured plus excess
        insurance.set_reserve(
            house, ACTOR, "CL1", reserve_cents=10_050_001, on="2026-03-20", reason="Huge"
        )
    reserved = insurance.set_reserve(
        house, ACTOR, "CL1", reserve_cents=1_000_000, on="2026-03-20", reason="Adjuster"
    )
    assert reserved["status"] == "reserved"
    assert reserved["incurred_cents"] == 1_000_000
    with pytest.raises(ValidationError):  # cap is reserve less the 50,000 excess
        insurance.pay_settlement(house, ACTOR, "CL1", amount_cents=950_001, paid_on="2026-04-01")
    with pytest.raises(StateError):  # cannot settle over an open reserve
        insurance.settle_claim(house, ACTOR, "CL1", on="2026-04-01", note="Done")
    part = insurance.pay_settlement(
        house, ACTOR, "CL1", amount_cents=400_000, paid_on="2026-04-01", payee="A. Patron"
    )
    # Reserve falls by the payment plus the excess absorbed once.
    assert part["reserve_cents"] == 550_000
    view = insurance.get_claim(house, "CL1")
    assert view["excess_applied_cents"] == 50_000
    assert view["excess_remaining_cents"] == 0
    assert view["incurred_cents"] == 950_000
    rest = insurance.pay_settlement(house, ACTOR, "CL1", amount_cents=550_000, paid_on="2026-05-01")
    assert rest["reserve_cents"] == 0
    settled = insurance.settle_claim(house, ACTOR, "CL1", on="2026-05-02", note="Paid in full")
    assert settled["status"] == "settled"
    assert settled["closed_on"] == "2026-05-02"
    assert settled["incurred_cents"] == 950_000
    movements = insurance.list_reserve_movements(house, "CL1")
    assert [row["delta_cents"] for row in movements] == [1_000_000, -450_000, -550_000]
    assert [row["kind"] for row in movements] == ["reserve", "settlement", "settlement"]


def test_costs_recovery_and_incurred(house: sqlite3.Connection) -> None:
    bound(house)
    reserved_claim(house)
    with pytest.raises(ValidationError):  # nothing paid out to recover yet
        insurance.record_recovery(house, ACTOR, "CL1", amount_cents=1, received_on="2026-04-01")
    insurance.pay_claim_costs(
        house, ACTOR, "CL1", amount_cents=25_000, paid_on="2026-04-01", payee="Solicitors"
    )
    view = insurance.get_claim(house, "CL1")
    assert view["reserve_cents"] == 1_000_000  # costs sit outside the reserve
    assert view["incurred_cents"] == 1_025_000
    insurance.pay_settlement(house, ACTOR, "CL1", amount_cents=950_000, paid_on="2026-05-01")
    insurance.settle_claim(house, ACTOR, "CL1", on="2026-05-02", note="Settled")
    with pytest.raises(ValidationError):  # capped at paid out: 950,000 + 25,000
        insurance.record_recovery(
            house, ACTOR, "CL1", amount_cents=975_001, received_on="2026-06-01"
        )
    recovery = insurance.record_recovery(
        house,
        ACTOR,
        "CL1",
        amount_cents=100_000,
        received_on="2026-06-01",
        source="Cleaning contractor's insurer",
    )
    assert recovery["incurred_cents"] == 875_000
    entries = insurance.list_claim_payments(house, "CL1")
    assert [row["kind"] for row in entries] == ["costs", "settlement", "recovery"]


def test_deny_withdraw_reopen(house: sqlite3.Connection) -> None:
    bound(house)
    reserved_claim(house, reserve_cents=300_000)
    denied = insurance.deny_claim(house, ACTOR, "CL1", on="2026-04-01", note="Excluded peril")
    assert denied["status"] == "denied"
    assert denied["reserve_cents"] == 0
    movements = insurance.list_reserve_movements(house, "CL1")
    assert movements[-1]["kind"] == "release"
    assert movements[-1]["delta_cents"] == -300_000
    with pytest.raises(StateError):  # closed claims take no settlement
        insurance.pay_settlement(house, ACTOR, "CL1", amount_cents=1, paid_on="2026-04-02")
    reopened = insurance.reopen_claim(
        house, ACTOR, "CL1", on="2026-09-01", note="Ombudsman directed review"
    )
    assert reopened["status"] == "reopened"
    assert reopened["closed_on"] is None
    insurance.investigate_claim(house, ACTOR, "CL1", on="2026-09-05")
    insurance.set_reserve(
        house, ACTOR, "CL1", reserve_cents=100_000, on="2026-09-10", reason="Revised"
    )
    withdrawn = insurance.withdraw_claim(
        house, ACTOR, "CL1", on="2026-10-01", note="Claimant withdrew"
    )
    assert withdrawn["status"] == "withdrawn"
    with pytest.raises(StateError):  # reopen window is a year from closure
        insurance.reopen_claim(house, ACTOR, "CL1", on="2027-10-03", note="Too late")
    assert insurance.reopen_claim(house, ACTOR, "CL1", on="2027-10-02", note="In time")


def test_cover_gate(house: sqlite3.Connection) -> None:
    gate = insurance.cover_gate(house, "GRAND", on="2026-06-01", kind="public_liability")
    assert gate["covered"] is False
    assert gate["blockers"][0]["code"] == "cover_missing"
    bound(house)
    gate = insurance.cover_gate(
        house,
        "GRAND",
        on="2026-06-01",
        kind="public_liability",
        minimum_sum_insured_cents=20_000_000,
    )
    assert gate["covered"] is False
    assert gate["blockers"][0]["code"] == "sum_insured_below_minimum"
    assert gate["policy_code"] == "PL1"
    assert gate["excess_cents"] == 50_000
    gate = insurance.cover_gate(house, "GRAND", on="2026-06-01", kind="public_liability")
    assert gate["covered"] is True
    codes = {warning["code"] for warning in gate["warnings"]}
    assert "premium_overdue" in codes  # only the first instalment is paid
    # Organisation-wide cover answers for any venue.
    liability(
        house,
        code="orgcyber",
        venue_code=None,
        kind="cyber",
        premium_cents=10_000,
        instalment_count=1,
    )
    insurance.pay_premium(house, ACTOR, "ORGCYBER", amount_cents=10_000, paid_on="2025-12-20")
    insurance.bind_policy(house, ACTOR, "ORGCYBER", on="2025-12-21", policy_number="SM-CY-001")
    venues.add_venue(house, ACTOR, code="studio", name="Studio")
    gate = insurance.cover_gate(house, "STUDIO", on="2026-06-01", kind="cyber")
    assert gate["covered"] is True
    assert gate["organisation_wide"] is True
    gate = insurance.cover_gate(house, "GRAND", on="2026-12-15", kind="public_liability")
    assert "policy_expiring" in {warning["code"] for warning in gate["warnings"]}


def test_premium_ledger_and_claims_summary(house: sqlite3.Connection) -> None:
    bound(house)
    paid_in_full(house)
    reserved_claim(house)
    insurance.pay_claim_costs(house, ACTOR, "CL1", amount_cents=25_000, paid_on="2026-04-01")
    ledger = insurance.premium_ledger_report(house, venue_code="GRAND", year=2026)
    assert ledger["paid_cents"] == 328_500  # 365,000 less the December deposit
    assert ledger["outstanding_cents"] == 0
    summary = insurance.claims_summary_report(house)
    assert summary["claims"] == 1
    assert summary["open_claims"] == 1
    assert summary["incurred_cents"] == 1_025_000
    assert summary["premium_cents"] == 365_000
    # 1,025,000 / 365,000 = 280.82% to the nearest basis point.
    assert summary["loss_ratio_bp"] == 28_082
    row = summary["rows"][0]
    assert row["policy_code"] == "PL1"
    assert row["reserve_cents"] == 1_000_000
    named = insurance.claims_summary_report(house, policy_code="PL1")
    assert named["rows"][0]["loss_ratio_bp"] == 28_082
    empty = insurance.claims_summary_report(house, kind="cyber")
    assert empty["rows"] == []
    assert empty["loss_ratio_bp"] is None


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert (
        run(
            "insurance",
            "policy-create",
            "pl1",
            "public_liability",
            "Stage Mutual",
            "2026-01-01",
            "2026-12-31",
            "100000.00",
            "3650.00",
            "--venue",
            "GRAND",
            "--excess",
            "500.00",
            "--instalments",
            "10",
        )
        == 0
    )
    assert run("insurance", "gate", "GRAND", "2026-06-01", "public_liability") == 1
    assert run("insurance", "premium-pay", "PL1", "365.00", "2025-12-20") == 0
    assert run("insurance", "policy-bind", "PL1", "2025-12-21", "--number", "SM-1") == 0
    assert run("insurance", "gate", "GRAND", "2026-06-01", "public_liability") == 0
    assert "COVERED" in capsys.readouterr().out
    assert (
        run(
            "insurance",
            "policy-endorse",
            "PL1",
            "2026-07-02",
            "Pyrotechnics extension",
            "--annual-delta",
            "365.00",
        )
        == 0
    )
    assert (
        run(
            "insurance",
            "policy-endorse",
            "PL1",
            "2026-08-01",
            "Reduced late-night extension",
            "--annual-delta=-365.00",
        )
        == 0
    )
    assert (
        run(
            "insurance",
            "claim-notify",
            "PL1",
            "cl1",
            "2026-03-10",
            "2026-03-12",
            "A. Patron",
            "Tripped on the aisle step",
            "--estimated",
            "12000.00",
        )
        == 0
    )
    assert run("insurance", "claim-investigate", "CL1", "2026-03-15") == 0
    assert (
        run(
            "insurance",
            "claim-reserve",
            "CL1",
            "10000.00",
            "2026-03-20",
            "--reason",
            "Adjuster estimate",
        )
        == 0
    )
    assert run("insurance", "claim-costs", "CL1", "250.00", "2026-04-01") == 0
    assert run("insurance", "claim-settlement", "CL1", "9500.00", "2026-05-01") == 0
    assert run("insurance", "claim-settle", "CL1", "2026-05-02", "--note", "Settled") == 0
    assert run("insurance", "claim-recovery", "CL1", "1000.00", "2026-06-01") == 0
    assert run("insurance", "policy-list", "--venue", "GRAND") == 0
    assert run("insurance", "policy-show", "PL1") == 0
    assert run("insurance", "instalment-list", "PL1", "--on", "2026-06-01") == 0
    assert run("insurance", "premium-list", "PL1") == 0
    assert run("insurance", "endorsement-list", "PL1") == 0
    assert run("insurance", "claim-list", "--policy", "PL1") == 0
    assert run("insurance", "claim-show", "CL1") == 0
    assert run("insurance", "reserve-list", "CL1") == 0
    assert run("insurance", "claim-payments", "CL1") == 0
    assert run("insurance", "expiry", "2026-11-01") == 0
    assert run("insurance", "premium-ledger", "--venue", "GRAND", "--year", "2026") == 0
    assert run("insurance", "claims-summary") == 0
    assert (
        run("insurance", "policy-renew", "PL1", "pl27", "2027-01-01", "2027-12-31", "3800.00") == 0
    )
    # Mutations still demand an actor.
    assert run("insurance", "premium-pay", "PL1", "1.00", "2026-06-01", actor=None) == 2


def test_migration_from_schema_52(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 52:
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
        assert current_version(conn) == SCHEMA_VERSION >= 53
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "insurance_policies",
            "insurance_endorsements",
            "insurance_instalments",
            "insurance_premium_payments",
            "insurance_claims",
            "insurance_claim_reserves",
            "insurance_claim_payments",
        } <= tables
        # The pre-existing venue survives the migration untouched.
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()


def test_cli_policy_lifecycle(run: Callable[..., int]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    base = ["insurance", "policy-create"]
    tail = ["Stage Mutual", "2026-01-01", "2026-12-31", "10000.00", "1200.00", "--venue", "GRAND"]
    assert run(*base, "dec1", "cyber", *tail) == 0
    assert run("insurance", "policy-decline", "DEC1", "2025-12-22", "--note", "Terms refused") == 0
    assert run(*base, "can1", "property", *tail) == 0
    assert run("insurance", "premium-pay", "CAN1", "1200.00", "2025-12-20") == 0
    assert run("insurance", "policy-bind", "CAN1", "2025-12-21", "--number", "SM-9") == 0
    assert (
        run(
            "insurance",
            "policy-cancel",
            "CAN1",
            "2026-07-02",
            "insurer",
            "--note",
            "Insurer withdrew",
        )
        == 0
    )
    assert run("insurance", "premium-refund", "CAN1", "100.00", "2026-07-10") == 0
    assert run(*base, "lap1", "equipment", *tail, "--instalments", "12") == 0
    assert run("insurance", "premium-pay", "LAP1", "100.00", "2025-12-20") == 0
    assert run("insurance", "policy-bind", "LAP1", "2025-12-21", "--number", "SM-10") == 0
    assert (
        run("insurance", "policy-lapse", "LAP1", "2026-03-01", "--note", "Instalments unpaid") == 0
    )
    assert run(*base, "exp1", "motor", *tail) == 0
    assert run("insurance", "premium-pay", "EXP1", "1200.00", "2025-12-20") == 0
    assert run("insurance", "policy-bind", "EXP1", "2025-12-21", "--number", "SM-11") == 0
    assert run("insurance", "policy-expire", "EXP1", "2027-01-02") == 0
    assert run("insurance", "policy-list", "--status", "expired") == 0
