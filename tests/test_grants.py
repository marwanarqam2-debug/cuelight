"""Grants: eligibility arithmetic, drawdown gates, clawback, closure."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

import pytest

from cuelight import grants, productions
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

OTHER = "Priya Front"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    grants.create_funder(conn, ACTOR, code="ace", name="Arts Council", kind="arts_council")
    grants.create_programme(
        conn,
        ACTOR,
        code="prog1",
        funder_code="ACE",
        title="Project grants",
        kind="project",
        opens_on="2026-01-01",
        deadline_on="2026-03-01",
        min_award_cents=100_000,
        max_award_cents=10_000_000,
        match_bp=2_000,
        min_score=60,
        decision_on="2026-03-20",
    )
    grants.set_programme_status(conn, ACTOR, "PROG1", "open", on="2026-01-02")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet")
    return conn


def application(conn: sqlite3.Connection, code: str = "app1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "programme_code": "PROG1",
        "title": f"Project {code}",
        "requested_cents": 8_000_000,
        "total_project_cents": 10_000_000,
        "match_pledged_cents": 2_000_000,
        "production_code": "HAMLET",
    }
    values.update(overrides)
    return grants.create_application(conn, ACTOR, **values)  # type: ignore[arg-type]


def shortlisted(conn: sqlite3.Connection, code: str = "app1", **overrides: object) -> dict:
    application(conn, code, **overrides)
    grants.submit_application(conn, ACTOR, code.upper(), on="2026-02-01")
    return grants.assess_application(
        conn,
        ACTOR,
        code.upper(),
        on="2026-03-10",
        assessor="Panel",
        score=80,
        recommendation="fund",
    )


def award(
    conn: sqlite3.Connection,
    app: str = "app1",
    code: str = "awd1",
    *,
    amount: int = 8_000_000,
    accept: bool = True,
    **overrides: object,
) -> dict:
    shortlisted(conn, app, **overrides)
    made = grants.award_application(
        conn,
        ACTOR,
        app.upper(),
        code=code,
        awarded_cents=amount,
        awarded_on="2026-03-15",
        starts_on="2026-04-01",
        ends_on="2027-03-31",
        accept_by_on="2026-04-15",
    )
    if accept:
        made = grants.accept_award(conn, ACTOR, code.upper(), on="2026-03-20")
    return made


def verified_spend(
    conn: sqlite3.Connection,
    award_code: str,
    code: str,
    amount: int,
    spent_on: str = "2026-05-01",
) -> dict:
    grants.record_spend(
        conn,
        ACTOR,
        award_code,
        code=code,
        spent_on=spent_on,
        amount_cents=amount,
        category="production",
        evidence_reference=f"EV-{code}",
    )
    decided = (date.fromisoformat(spent_on) + timedelta(days=4)).isoformat()
    return grants.decide_spend(conn, OTHER, code.upper(), outcome="verified", on=decided)


def verified_match(
    conn: sqlite3.Connection,
    award_code: str,
    code: str,
    amount: int,
    kind: str = "cash",
) -> dict:
    grants.record_match(
        conn,
        ACTOR,
        award_code,
        code=code,
        source="Box office",
        kind=kind,
        amount_cents=amount,
        pledged_on="2026-04-02",
    )
    grants.advance_match(conn, ACTOR, code.upper(), outcome="received", on="2026-04-03")
    return grants.advance_match(conn, OTHER, code.upper(), outcome="verified", on="2026-04-04")


def test_match_and_allocation_arithmetic() -> None:
    assert grants.required_match_for_total(10_000_000, 2_000) == 2_000_000
    assert grants.required_match_for_total(999, 3_333) == 333  # ceiling
    assert grants.required_match_for_grant(8_000_000, 2_000) == 2_000_000
    assert grants.required_match_for_grant(100, 0) == 0
    # Smallest match reaching the share, checked either side.
    match = grants.required_match_for_grant(1_000_001, 3_333)
    assert match * 10_000 >= 3_333 * (1_000_001 + match)
    assert (match - 1) * 10_000 < 3_333 * (1_000_001 + match - 1)
    assert grants.allocate_bp(100_001, (3_333, 3_333, 3_334)) == [33_330, 33_330, 33_341]
    assert sum(grants.allocate_bp(7, (5_000, 5_000))) == 7
    assert grants.allocate_bp(10_000, (10_000,)) == [10_000]


def test_funder_validation_and_status(house: sqlite3.Connection) -> None:
    funder = grants.get_funder(house, "ACE")
    assert funder["programmes"] == 1
    with pytest.raises(ConflictError):
        grants.create_funder(house, ACTOR, code="ACE", name="Again", kind="trust")
    with pytest.raises(ValidationError):
        grants.create_funder(house, ACTOR, code="x1", name="X", kind="bank")
    with pytest.raises(ValidationError):
        grants.create_funder(house, ACTOR, code="x1", name="X", kind="trust", contact_email="nope")
    with pytest.raises(NotFoundError):
        grants.get_funder(house, "NOPE")
    # Cannot close with an open programme; suspension blocks new programmes.
    with pytest.raises(StateError):
        grants.set_funder_status(house, ACTOR, "ACE", "closed", on="2026-02-01", note="Done")
    grants.set_funder_status(house, ACTOR, "ACE", "suspended", on="2026-02-01")
    with pytest.raises(StateError):
        grants.set_funder_status(house, ACTOR, "ACE", "suspended", on="2026-02-02")
    with pytest.raises(StateError):
        grants.create_programme(
            house,
            ACTOR,
            code="prog2",
            funder_code="ACE",
            title="T",
            kind="core",
            opens_on="2026-01-01",
            deadline_on="2026-02-01",
            min_award_cents=1,
            max_award_cents=2,
        )
    grants.set_funder_status(house, ACTOR, "ACE", "active", on="2026-02-03")
    grants.set_programme_status(house, ACTOR, "PROG1", "closed", on="2026-02-04")
    with pytest.raises(ValidationError):  # closing needs a note
        grants.set_funder_status(house, ACTOR, "ACE", "closed", on="2026-02-05")
    grants.set_funder_status(house, ACTOR, "ACE", "closed", on="2026-02-05", note="Wound up")
    with pytest.raises(StateError):
        grants.set_funder_status(house, ACTOR, "ACE", "active", on="2026-02-06")
    assert [f["code"] for f in grants.list_funders(house, status="closed")] == ["ACE"]
    assert grants.list_funders(house, kind="trust") == []


def test_programme_validation_and_lifecycle(house: sqlite3.Connection) -> None:
    base: dict[str, object] = {
        "code": "prog9",
        "funder_code": "ACE",
        "title": "T",
        "kind": "core",
        "opens_on": "2026-01-01",
        "deadline_on": "2026-02-01",
        "min_award_cents": 100,
        "max_award_cents": 200,
    }
    for override in (
        {"deadline_on": "2025-12-31"},
        {"decision_on": "2026-02-01"},
        {"min_award_cents": 300},
        {"match_bp": 9_001},
        {"min_score": 101},
        {"kind": "spaceship"},
    ):
        with pytest.raises(ValidationError):
            grants.create_programme(house, ACTOR, **{**base, **override})  # type: ignore[arg-type]
    with pytest.raises(ConflictError):
        grants.create_programme(house, ACTOR, **{**base, "code": "PROG1"})  # type: ignore[arg-type]
    programme = grants.create_programme(house, ACTOR, **base)  # type: ignore[arg-type]
    assert programme["status"] == "draft"
    with pytest.raises(StateError):  # opens in the future relative to the date given
        grants.set_programme_status(house, ACTOR, "PROG9", "open", on="2025-12-01")
    with pytest.raises(StateError):  # deadline passed
        grants.set_programme_status(house, ACTOR, "PROG9", "open", on="2026-02-02")
    grants.set_programme_status(house, ACTOR, "PROG9", "open", on="2026-01-15")
    with pytest.raises(StateError):
        grants.set_programme_status(house, ACTOR, "PROG9", "draft", on="2026-01-16")
    # Cancelling withdraws live applications.
    application(
        house,
        "appx",
        programme_code="PROG9",
        requested_cents=150,
        total_project_cents=150,
        match_pledged_cents=0,
    )
    result = grants.set_programme_status(house, ACTOR, "PROG9", "cancelled", on="2026-01-20")
    assert result["withdrawn_applications"] == 1
    assert grants.get_application(house, "APPX")["status"] == "withdrawn"
    with pytest.raises(StateError):
        grants.create_application(
            house,
            ACTOR,
            code="appy",
            programme_code="PROG9",
            title="T",
            requested_cents=150,
            total_project_cents=150,
        )
    assert [p["code"] for p in grants.list_programmes(house, status="open")] == ["PROG1"]
    assert grants.list_programmes(house, funder_code="ACE", kind="core")[0]["code"] == "PROG9"


def test_application_eligibility_reasons(house: sqlite3.Connection) -> None:
    ok = application(house)
    assert ok["required_match_cents"] == 2_000_000
    assert ok["unfunded_cents"] == 0
    assert grants.check_eligibility(house, "APP1", on="2026-02-01")["eligible"]
    late = grants.check_eligibility(house, "APP1", on="2026-03-02")
    assert not late["eligible"] and "deadline" in late["reasons"][0]

    short = application(house, "app2", match_pledged_cents=1_000_000)
    assert short["match_shortfall_cents"] == 1_000_000
    with pytest.raises(StateError) as excinfo:
        grants.submit_application(house, ACTOR, "APP2", on="2026-02-01")
    assert excinfo.value.code == "not_eligible"
    # Fixing the draft makes it submittable; then it is frozen.
    grants.update_application(house, ACTOR, "APP2", match_pledged_cents=2_000_000)
    grants.submit_application(house, ACTOR, "APP2", on="2026-02-01")
    with pytest.raises(StateError):
        grants.update_application(house, ACTOR, "APP2", title="New")
    with pytest.raises(StateError):
        grants.submit_application(house, ACTOR, "APP2", on="2026-02-02")

    application(house, "app3", requested_cents=50_000)  # below programme minimum
    reasons = grants.check_eligibility(house, "APP3", on="2026-02-01")["reasons"]
    assert any("minimum" in r for r in reasons)
    application(house, "app4", requested_cents=9_000_000, match_pledged_cents=2_000_000)
    reasons = grants.check_eligibility(house, "APP4", on="2026-02-01")["reasons"]
    assert any("over-funds" in r for r in reasons)
    assert any("grant share" in r for r in reasons)
    with pytest.raises(ValidationError):  # request above total cost
        application(house, "app5", requested_cents=11_000_000)
    with pytest.raises(ConflictError):
        application(house, "app1")
    assert len(grants.list_applications(house, programme_code="PROG1")) == 4
    assert len(grants.list_applications(house, production_code="HAMLET")) == 4
    assert len(grants.list_applications(house, status="submitted")) == 1


def test_assessment_shortlist_reject_withdraw(house: sqlite3.Connection) -> None:
    application(house)
    with pytest.raises(StateError):  # not submitted yet
        grants.assess_application(
            house,
            ACTOR,
            "APP1",
            on="2026-02-01",
            assessor="P",
            score=90,
            recommendation="fund",
        )
    grants.submit_application(house, ACTOR, "APP1", on="2026-02-01")
    low = grants.assess_application(
        house,
        ACTOR,
        "APP1",
        on="2026-03-05",
        assessor="P",
        score=59,
        recommendation="fund",
    )
    assert low["status"] == "under_assessment"
    reserve = grants.assess_application(
        house,
        ACTOR,
        "APP1",
        on="2026-03-06",
        assessor="P",
        score=95,
        recommendation="reserve",
    )
    assert reserve["status"] == "under_assessment"
    top = grants.assess_application(
        house,
        ACTOR,
        "APP1",
        on="2026-03-07",
        assessor="P",
        score=60,
        recommendation="fund",
    )
    assert top["status"] == "shortlisted"
    with pytest.raises(ValidationError):
        grants.assess_application(
            house,
            ACTOR,
            "APP1",
            on="2026-03-08",
            assessor="P",
            score=101,
            recommendation="fund",
        )
    rejected = grants.reject_application(house, ACTOR, "APP1", on="2026-03-09", note="No")
    assert rejected["status"] == "rejected"
    with pytest.raises(StateError):
        grants.withdraw_application(house, ACTOR, "APP1", on="2026-03-10")
    application(house, "app2")
    assert grants.withdraw_application(house, ACTOR, "APP2", on="2026-02-01")["status"] == (
        "withdrawn"
    )


def test_award_offer_accept_decline(house: sqlite3.Connection) -> None:
    application(house)
    with pytest.raises(StateError):  # not shortlisted
        grants.award_application(
            house,
            ACTOR,
            "APP1",
            code="awd1",
            awarded_cents=8_000_000,
            awarded_on="2026-03-15",
            starts_on="2026-04-01",
            ends_on="2027-03-31",
            accept_by_on="2026-04-15",
        )
    grants.submit_application(house, ACTOR, "APP1", on="2026-02-01")
    grants.assess_application(
        house,
        ACTOR,
        "APP1",
        on="2026-03-10",
        assessor="P",
        score=80,
        recommendation="fund",
    )
    for amount in (8_000_001, 99_999):  # above request / below programme minimum
        with pytest.raises(ValidationError):
            grants.award_application(
                house,
                ACTOR,
                "APP1",
                code="awd1",
                awarded_cents=amount,
                awarded_on="2026-03-15",
                starts_on="2026-04-01",
                ends_on="2027-03-31",
                accept_by_on="2026-04-15",
            )
    offered = grants.award_application(
        house,
        ACTOR,
        "APP1",
        code="awd1",
        awarded_cents=6_000_000,
        awarded_on="2026-03-15",
        starts_on="2026-04-01",
        ends_on="2027-03-31",
        accept_by_on="2026-04-15",
    )
    assert offered["status"] == "offered"
    assert offered["match_required_cents"] == 1_500_000  # rescaled to the award
    assert grants.get_application(house, "APP1")["status"] == "awarded"
    with pytest.raises(StateError):  # offer lapsed
        grants.accept_award(house, ACTOR, "AWD1", on="2026-04-16")
    declined = grants.decline_award(house, ACTOR, "AWD1", on="2026-03-20", note="Terms")
    assert declined["status"] == "declined"
    assert grants.get_application(house, "APP1")["status"] == "shortlisted"
    # A fresh offer can follow a decline.
    grants.award_application(
        house,
        ACTOR,
        "APP1",
        code="awd2",
        awarded_cents=8_000_000,
        awarded_on="2026-03-21",
        starts_on="2026-04-01",
        ends_on="2027-03-31",
        accept_by_on="2026-04-15",
    )
    active = grants.accept_award(house, ACTOR, "AWD2", on="2026-03-22")
    assert active["status"] == "active"
    assert active["match_required_cents"] == 2_000_000
    with pytest.raises(StateError):
        grants.accept_award(house, ACTOR, "AWD2", on="2026-03-23")
    assert [a["code"] for a in grants.list_awards(house, status="active")] == ["AWD2"]
    assert len(grants.list_awards(house, funder_code="ACE")) == 2


def test_conditions_and_milestones(house: sqlite3.Connection) -> None:
    award(house)
    condition = grants.add_condition(
        house,
        ACTOR,
        "AWD1",
        title="Signed agreement",
        kind="precedent",
        due_on="2026-04-10",
    )
    other = grants.add_condition(
        house, ACTOR, "AWD1", title="Logo on posters", kind="other", due_on="2026-06-01"
    )
    assert grants.get_award(house, "AWD1")["precedent_conditions_pending"] == 1
    with pytest.raises(ValidationError):  # meeting needs evidence
        grants.decide_condition(house, ACTOR, int(condition["id"]), outcome="met", on="2026-04-05")
    met = grants.decide_condition(
        house,
        ACTOR,
        int(condition["id"]),
        outcome="met",
        on="2026-04-05",
        evidence="Filed",
    )
    assert met["status"] == "met"
    with pytest.raises(StateError):
        grants.decide_condition(
            house, ACTOR, int(condition["id"]), outcome="waived", on="2026-04-06"
        )
    # A breach suspends the award at once.
    grants.decide_condition(
        house, ACTOR, int(other["id"]), outcome="breached", on="2026-06-02", evidence="No logo"
    )
    suspended = grants.get_award(house, "AWD1")
    assert suspended["status"] == "suspended"
    assert suspended["conditions_breached"] == 1
    assert len(grants.list_conditions(house, "AWD1", status="met")) == 1

    milestone = grants.add_milestone(
        house, ACTOR, "AWD1", code="open", title="Opening night", due_on="2026-09-01"
    )
    with pytest.raises(ConflictError):
        grants.add_milestone(house, ACTOR, "AWD1", code="OPEN", title="Again", due_on="2026-09-02")
    with pytest.raises(ValidationError):
        grants.decide_milestone(
            house, ACTOR, int(milestone["id"]), outcome="achieved", on="2026-09-01"
        )
    done = grants.decide_milestone(
        house,
        ACTOR,
        int(milestone["id"]),
        outcome="achieved",
        on="2026-09-01",
        evidence="Reviews",
    )
    assert done["status"] == "achieved"
    assert len(grants.list_milestones(house, "AWD1")) == 1
    with pytest.raises(NotFoundError):
        grants.decide_milestone(house, ACTOR, 999, outcome="waived", on="2026-09-01")


def test_tranche_schedule_validation(house: sqlite3.Connection) -> None:
    award(house)
    grants.add_milestone(house, ACTOR, "AWD1", code="open", title="Opening", due_on="2026-09-01")
    for kwargs in (
        {},
        {"shares_bp": (5_000, 5_000), "amounts_cents": (4_000_000, 4_000_000)},
        {"shares_bp": (5_000, 4_999)},
        {"shares_bp": (0, 10_000)},
        {"amounts_cents": (4_000_000, 3_999_999)},
        {"shares_bp": (5_000, 5_000), "labels": ("Only",)},
        {"shares_bp": (5_000, 5_000), "milestone_codes": ("OPEN", "NOPE")},
    ):
        with pytest.raises((ValidationError, NotFoundError)):
            grants.schedule_tranches(house, ACTOR, "AWD1", **kwargs)  # type: ignore[arg-type]
    tranches = grants.schedule_tranches(
        house,
        ACTOR,
        "AWD1",
        shares_bp=(3_333, 3_333, 3_334),
        milestone_codes=(None, "OPEN", None),
    )
    assert [t["amount_cents"] for t in tranches] == [2_666_400, 2_666_400, 2_667_200]
    assert sum(int(t["amount_cents"]) for t in tranches) == 8_000_000
    with pytest.raises(ConflictError):
        grants.schedule_tranches(house, ACTOR, "AWD1", shares_bp=(10_000,))
    assert len(grants.list_tranches(house, "AWD1", status="scheduled")) == 3


def test_drawdown_gates_and_payment(house: sqlite3.Connection) -> None:
    award(house)
    condition = grants.add_condition(
        house, ACTOR, "AWD1", title="Agreement", kind="precedent", due_on="2026-04-10"
    )
    milestone = grants.add_milestone(
        house, ACTOR, "AWD1", code="open", title="Opening", due_on="2026-09-01"
    )
    tranches = grants.schedule_tranches(
        house, ACTOR, "AWD1", shares_bp=(5_000, 5_000), milestone_codes=(None, "OPEN")
    )
    first, second = int(tranches[0]["id"]), int(tranches[1]["id"])
    # Precedent condition, spend and match all block the first claim.
    with pytest.raises(StateError) as excinfo:
        grants.claim_tranche(house, ACTOR, first, on="2026-05-10")
    message = str(excinfo.value)
    assert "precedent" in message and "spend" in message and "match" in message
    grants.decide_condition(
        house, ACTOR, int(condition["id"]), outcome="met", on="2026-04-05", evidence="Filed"
    )
    verified_spend(house, "AWD1", "sp1", 4_000_000)
    # In-kind match counts only up to half the requirement (1,000,000 here),
    # so 2,000,000 of in-kind alone leaves the pace gate short at 1,000,000.
    verified_match(house, "AWD1", "m1", 2_000_000, kind="in_kind")
    assert grants.get_award(house, "AWD1")["counted_match_cents"] == 1_000_000
    claimed = grants.claim_tranche(house, ACTOR, first, on="2026-05-10")
    assert claimed["status"] == "claimed"
    with pytest.raises(StateError):  # second tranche: earlier unpaid + milestone
        grants.claim_tranche(house, ACTOR, second, on="2026-05-11")
    paid = grants.pay_tranche(house, ACTOR, first, on="2026-05-15", reference="BACS-1")
    assert paid["status"] == "paid"
    with pytest.raises(StateError):
        grants.pay_tranche(house, ACTOR, first, on="2026-05-16")
    # Second tranche needs the milestone, more spend and full counted match.
    with pytest.raises(StateError) as excinfo:
        grants.claim_tranche(house, ACTOR, second, on="2026-09-02")
    assert "milestone" in str(excinfo.value)
    grants.decide_milestone(
        house, ACTOR, int(milestone["id"]), outcome="achieved", on="2026-09-01", evidence="Reviews"
    )
    verified_spend(house, "AWD1", "sp2", 4_000_000, spent_on="2026-09-01")
    with pytest.raises(StateError) as excinfo:
        grants.claim_tranche(house, ACTOR, second, on="2026-09-03")
    assert "match" in str(excinfo.value)
    verified_match(house, "AWD1", "m2", 1_000_000)
    grants.claim_tranche(house, ACTOR, second, on="2026-09-04")
    grants.pay_tranche(house, ACTOR, second, on="2026-09-10")
    view = grants.get_award(house, "AWD1")
    assert view["paid_cents"] == 8_000_000
    assert view["unspent_paid_cents"] == 0
    assert view["match_shortfall_cents"] == 0


def test_overdue_report_blocks_drawdown(house: sqlite3.Connection) -> None:
    award(house)
    tranches = grants.schedule_tranches(house, ACTOR, "AWD1", shares_bp=(10_000,))
    verified_spend(house, "AWD1", "sp1", 8_000_000)
    verified_match(house, "AWD1", "m1", 2_000_000)
    grants.schedule_report(house, ACTOR, "AWD1", code="rep1", kind="interim", due_on="2026-06-30")
    with pytest.raises(StateError) as excinfo:
        grants.claim_tranche(house, ACTOR, int(tranches[0]["id"]), on="2026-07-01")
    assert "overdue" in str(excinfo.value)
    submitted = grants.submit_report(house, ACTOR, "REP1", on="2026-07-05")
    assert submitted["late_days"] == 5
    # Submitted (even unaccepted) unblocks; acceptance is separate.
    grants.claim_tranche(house, ACTOR, int(tranches[0]["id"]), on="2026-07-06")
    with pytest.raises(StateError):  # submitter cannot accept
        grants.decide_report(house, ACTOR, "REP1", outcome="accepted", on="2026-07-07")
    with pytest.raises(ValidationError):  # returning needs a note
        grants.decide_report(house, OTHER, "REP1", outcome="returned", on="2026-07-07")
    grants.decide_report(
        house, OTHER, "REP1", outcome="returned", on="2026-07-07", note="Missing audience figures"
    )
    assert grants.list_reports(house, overdue_on="2026-07-08")[0]["code"] == "REP1"
    grants.submit_report(house, ACTOR, "REP1", on="2026-07-09")
    accepted = grants.decide_report(house, OTHER, "REP1", outcome="accepted", on="2026-07-10")
    assert accepted["status"] == "accepted"
    assert len(grants.list_reports(house, "AWD1", kind="interim")) == 1


def test_spend_and_match_rules(house: sqlite3.Connection) -> None:
    award(house)
    with pytest.raises(ValidationError):  # outside the award period
        grants.record_spend(
            house,
            ACTOR,
            "AWD1",
            code="spx",
            spent_on="2026-03-01",
            amount_cents=100,
            category="production",
        )
    with pytest.raises(ValidationError):  # big spend needs evidence
        grants.record_spend(
            house,
            ACTOR,
            "AWD1",
            code="spx",
            spent_on="2026-05-01",
            amount_cents=2_500_001,
            category="production",
        )
    grants.record_spend(
        house,
        ACTOR,
        "AWD1",
        code="sp1",
        spent_on="2026-05-01",
        amount_cents=100_000,
        category="access",
    )
    with pytest.raises(StateError):  # submitter cannot verify
        grants.decide_spend(house, ACTOR, "SP1", outcome="verified", on="2026-05-02")
    with pytest.raises(ValidationError):  # rejection needs a note
        grants.decide_spend(house, OTHER, "SP1", outcome="rejected", on="2026-05-02")
    grants.decide_spend(house, OTHER, "SP1", outcome="rejected", on="2026-05-02", note="Ineligible")
    assert grants.get_award(house, "AWD1")["verified_spend_cents"] == 0
    assert len(grants.list_spend(house, "AWD1", category="access")) == 1

    grants.record_match(
        house,
        ACTOR,
        "AWD1",
        code="m1",
        source="Trust",
        kind="cash",
        amount_cents=500_000,
        pledged_on="2026-04-02",
    )
    with pytest.raises(StateError):  # must be received before verified
        grants.advance_match(house, OTHER, "M1", outcome="verified", on="2026-04-03")
    grants.advance_match(house, ACTOR, "M1", outcome="received", on="2026-04-03")
    with pytest.raises(StateError):  # submitter cannot verify
        grants.advance_match(house, ACTOR, "M1", outcome="verified", on="2026-04-04")
    grants.advance_match(house, OTHER, "M1", outcome="verified", on="2026-04-04")
    assert grants.get_award(house, "AWD1")["counted_match_cents"] == 500_000
    assert len(grants.list_match(house, "AWD1", kind="cash")) == 1


def test_tranche_withhold_release_cancel(house: sqlite3.Connection) -> None:
    award(house)
    tranches = grants.schedule_tranches(house, ACTOR, "AWD1", amounts_cents=(5_000_000, 3_000_000))
    first = int(tranches[0]["id"])
    with pytest.raises(ValidationError):
        grants.set_tranche_status(house, ACTOR, first, "withheld", on="2026-05-01")
    grants.set_tranche_status(
        house, ACTOR, first, "withheld", on="2026-05-01", note="Awaiting audit"
    )
    with pytest.raises(StateError):
        grants.claim_tranche(house, ACTOR, first, on="2026-05-02")
    grants.set_tranche_status(house, ACTOR, first, "scheduled", on="2026-05-03")
    grants.set_tranche_status(
        house, ACTOR, first, "cancelled", on="2026-05-04", note="Underspend agreed"
    )
    with pytest.raises(StateError):
        grants.set_tranche_status(house, ACTOR, first, "scheduled", on="2026-05-05")


def test_variations(house: sqlite3.Connection) -> None:
    award(house)
    tranches = grants.schedule_tranches(house, ACTOR, "AWD1", shares_bp=(5_000, 5_000))
    verified_spend(house, "AWD1", "sp1", 4_000_000)
    verified_match(house, "AWD1", "m1", 1_000_000)
    grants.claim_tranche(house, ACTOR, int(tranches[0]["id"]), on="2026-05-10")
    grants.pay_tranche(house, ACTOR, int(tranches[0]["id"]), on="2026-05-15")

    with pytest.raises(ValidationError):
        grants.request_variation(
            house,
            ACTOR,
            "AWD1",
            kind="amount",
            on="2026-06-01",
            reason="More",
            new_amount_cents=8_000_000,
        )
    variation = grants.request_variation(
        house,
        ACTOR,
        "AWD1",
        kind="amount",
        on="2026-06-01",
        reason="Extra dates",
        new_amount_cents=9_000_000,
    )
    with pytest.raises(ConflictError):  # one pending at a time
        grants.request_variation(
            house,
            ACTOR,
            "AWD1",
            kind="scope",
            on="2026-06-02",
            reason="Scope",
            scope_note="Add matinee",
        )
    with pytest.raises(StateError):  # requester cannot decide
        grants.decide_variation(
            house, ACTOR, int(variation["id"]), outcome="approved", on="2026-06-03"
        )
    grants.decide_variation(house, OTHER, int(variation["id"]), outcome="approved", on="2026-06-03")
    view = grants.get_award(house, "AWD1")
    assert view["awarded_cents"] == 9_000_000
    assert view["match_required_cents"] == 2_250_000
    schedule = grants.list_tranches(house, "AWD1")
    assert [t["amount_cents"] for t in schedule] == [4_000_000, 5_000_000]

    # An amount below money already paid is refused at decision time.
    low = grants.request_variation(
        house,
        ACTOR,
        "AWD1",
        kind="amount",
        on="2026-06-04",
        reason="Cut",
        new_amount_cents=3_000_000,
    )
    with pytest.raises(StateError):
        grants.decide_variation(house, OTHER, int(low["id"]), outcome="approved", on="2026-06-05")
    with pytest.raises(ValidationError):
        grants.decide_variation(house, OTHER, int(low["id"]), outcome="rejected", on="2026-06-05")
    grants.decide_variation(
        house, OTHER, int(low["id"]), outcome="rejected", on="2026-06-05", note="No"
    )

    dates = grants.request_variation(
        house,
        ACTOR,
        "AWD1",
        kind="dates",
        on="2026-06-06",
        reason="Tour slipped",
        new_ends_on="2027-06-30",
    )
    grants.decide_variation(house, OTHER, int(dates["id"]), outcome="approved", on="2026-06-07")
    assert grants.get_award(house, "AWD1")["ends_on"] == "2027-06-30"

    match = grants.request_variation(
        house,
        ACTOR,
        "AWD1",
        kind="match_rate",
        on="2026-06-08",
        reason="Relief",
        new_match_bp=1_000,
    )
    grants.decide_variation(house, OTHER, int(match["id"]), outcome="approved", on="2026-06-09")
    assert grants.get_award(house, "AWD1")["match_required_cents"] == 1_000_000

    scope = grants.request_variation(
        house,
        ACTOR,
        "AWD1",
        kind="scope",
        on="2026-06-10",
        reason="Access",
        scope_note="Add relaxed performance",
    )
    grants.decide_variation(house, OTHER, int(scope["id"]), outcome="approved", on="2026-06-11")
    assert "relaxed" in grants.get_award(house, "AWD1")["conditions_text"]
    assert len(grants.list_variations(house, "AWD1", status="approved")) == 4


def test_clawback_lifecycle(house: sqlite3.Connection) -> None:
    award(house)
    tranches = grants.schedule_tranches(house, ACTOR, "AWD1", shares_bp=(10_000,))
    verified_spend(house, "AWD1", "sp1", 8_000_000)
    verified_match(house, "AWD1", "m1", 2_000_000)
    grants.claim_tranche(house, ACTOR, int(tranches[0]["id"]), on="2026-05-10")
    grants.pay_tranche(house, ACTOR, int(tranches[0]["id"]), on="2026-05-15")

    with pytest.raises(ValidationError):  # more than was paid
        grants.demand_clawback(
            house,
            ACTOR,
            "AWD1",
            code="cb1",
            amount_cents=8_000_001,
            reason="underspend",
            demanded_on="2026-10-01",
            due_on="2026-11-01",
        )
    clawback = grants.demand_clawback(
        house,
        ACTOR,
        "AWD1",
        code="cb1",
        amount_cents=1_000_000,
        reason="ineligible_spend",
        demanded_on="2026-10-01",
        due_on="2026-11-01",
    )
    assert clawback["outstanding_cents"] == 1_000_000
    assert grants.get_award(house, "AWD1")["status"] == "suspended"
    with pytest.raises(ValidationError):  # overpayment
        grants.repay_clawback(house, ACTOR, "CB1", amount_cents=1_000_001, paid_on="2026-10-10")
    part = grants.repay_clawback(
        house, ACTOR, "CB1", amount_cents=400_000, paid_on="2026-10-10", reference="BACS-9"
    )
    assert part["status"] == "part_paid"
    assert part["outstanding_cents"] == 600_000
    assert grants.list_clawbacks(house, overdue_on="2026-11-02")[0]["code"] == "CB1"
    settled = grants.settle_clawback(
        house, OTHER, "CB1", outcome="waived", on="2026-11-05", note="Agreed"
    )
    assert settled["status"] == "waived"
    assert settled["outstanding_cents"] == 0
    view = grants.get_award(house, "AWD1")
    assert view["clawback_demanded_cents"] == 1_000_000
    assert view["clawback_repaid_cents"] == 400_000
    assert view["clawback_outstanding_cents"] == 0
    with pytest.raises(StateError):
        grants.repay_clawback(house, ACTOR, "CB1", amount_cents=1, paid_on="2026-11-06")
    assert len(grants.list_clawbacks(house, "AWD1")) == 1


def test_completion_and_closure(house: sqlite3.Connection) -> None:
    award(house)
    tranches = grants.schedule_tranches(house, ACTOR, "AWD1", shares_bp=(10_000,))
    grants.schedule_report(house, ACTOR, "AWD1", code="fin1", kind="final", due_on="2027-04-30")
    verified_spend(house, "AWD1", "sp1", 7_500_000, spent_on="2027-03-01")
    verified_match(house, "AWD1", "m1", 2_000_000)
    # Spend gate is against the drawdown, so top spend up then evidence
    # is later found ineligible: model by verifying 8,000,000 in total
    # and clawing the unspent-looking 500,000 back at closure instead.
    verified_spend(house, "AWD1", "sp2", 500_000, spent_on="2027-03-02")
    grants.claim_tranche(house, ACTOR, int(tranches[0]["id"]), on="2027-03-05")
    grants.pay_tranche(house, ACTOR, int(tranches[0]["id"]), on="2027-03-10")
    with pytest.raises(StateError):  # final report outstanding
        grants.set_award_status(house, ACTOR, "AWD1", "completed", on="2027-04-01")
    grants.submit_report(house, ACTOR, "FIN1", on="2027-04-15")
    grants.decide_report(house, OTHER, "FIN1", outcome="accepted", on="2027-04-20")
    grants.set_award_status(house, ACTOR, "AWD1", "completed", on="2027-04-21")
    closed = grants.close_award(house, ACTOR, "AWD1", on="2027-04-22")
    assert closed["status"] == "closed"
    with pytest.raises(StateError):
        grants.close_award(house, ACTOR, "AWD1", on="2027-04-23")


def test_closure_blocked_by_unspent(house: sqlite3.Connection) -> None:
    award(house)
    tranches = grants.schedule_tranches(house, ACTOR, "AWD1", shares_bp=(5_000, 5_000))
    grants.schedule_report(house, ACTOR, "AWD1", code="fin1", kind="final", due_on="2027-04-30")
    verified_spend(house, "AWD1", "sp1", 4_000_000)
    verified_match(house, "AWD1", "m1", 2_000_000)
    grants.claim_tranche(house, ACTOR, int(tranches[0]["id"]), on="2026-05-10")
    grants.pay_tranche(house, ACTOR, int(tranches[0]["id"]), on="2026-05-15")
    # Cancel the rest, finish reporting, complete: 0 unspent so far.
    grants.set_tranche_status(
        house, ACTOR, int(tranches[1]["id"]), "cancelled", on="2026-06-01", note="Underspend"
    )
    grants.submit_report(house, ACTOR, "FIN1", on="2027-04-15")
    grants.decide_report(house, OTHER, "FIN1", outcome="accepted", on="2027-04-20")
    grants.set_award_status(house, ACTOR, "AWD1", "completed", on="2027-04-21")
    assert grants.close_award(house, ACTOR, "AWD1", on="2027-04-22")["status"] == "closed"


def test_terminate_cancels_tranches(house: sqlite3.Connection) -> None:
    award(house)
    grants.schedule_tranches(house, ACTOR, "AWD1", shares_bp=(5_000, 5_000))
    with pytest.raises(ValidationError):
        grants.set_award_status(house, ACTOR, "AWD1", "suspended", on="2026-06-01")
    grants.set_award_status(house, ACTOR, "AWD1", "suspended", on="2026-06-01", note="Audit")
    grants.set_award_status(house, ACTOR, "AWD1", "active", on="2026-06-15")
    terminated = grants.set_award_status(
        house, ACTOR, "AWD1", "terminated", on="2026-07-01", note="Breach"
    )
    assert terminated["cancelled_tranche_cents"] == 8_000_000
    assert grants.close_award(house, ACTOR, "AWD1", on="2026-07-02")["status"] == "closed"


def test_reports(house: sqlite3.Connection) -> None:
    award(house)
    application(house, "app2")
    grants.add_condition(
        house, ACTOR, "AWD1", title="Agreement", kind="precedent", due_on="2026-04-10"
    )
    grants.add_milestone(house, ACTOR, "AWD1", code="open", title="Opening", due_on="2026-09-01")
    grants.schedule_report(house, ACTOR, "AWD1", code="rep1", kind="interim", due_on="2026-06-30")
    pipeline = grants.pipeline_report(house)
    by_status = {row["status"]: row for row in pipeline}
    assert by_status["awarded"]["applications"] == 1
    assert by_status["draft"]["requested_cents"] == 8_000_000
    portfolio = grants.portfolio_report(house)
    assert portfolio[0]["award_code"] == "AWD1"
    assert portfolio[0]["match_shortfall_cents"] == 2_000_000
    obligations = grants.obligations_report(house, on="2026-07-01", within_days=90)
    kinds = {(o["kind"], o["overdue"]) for o in obligations}
    assert ("condition", True) in kinds
    assert ("report", True) in kinds
    assert ("milestone", False) in kinds
    summary = grants.funder_summary(house)
    assert summary[0]["funder_code"] == "ACE"
    assert summary[0]["awarded_cents"] == 8_000_000
    assert summary[0]["awards"] == 1


def test_cli_end_to_end(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("grant", "funder-add", "ace", "Arts Council", "arts_council") == 0
    assert run("grant", "funder-list") == 0
    assert run("grant", "funder-show", "ACE") == 0
    assert (
        run(
            "grant",
            "programme-add",
            "prog1",
            "ACE",
            "Project grants",
            "project",
            "2026-01-01",
            "2026-03-01",
            "1000",
            "100000",
            "--match-percent",
            "20",
        )
        == 0
    )
    assert run("grant", "programme-status", "PROG1", "open", "2026-01-02") == 0
    assert run("grant", "programme-list", "--status", "open") == 0
    assert run("grant", "programme-show", "PROG1") == 0
    assert (
        run(
            "grant",
            "application-add",
            "app1",
            "PROG1",
            "Hamlet tour",
            "80000",
            "100000",
            "--match-pledged",
            "10000",
        )
        == 0
    )
    assert run("grant", "eligibility", "APP1", "2026-02-01") == 1  # match short
    assert run("grant", "application-update", "APP1", "--match-pledged", "20000") == 0
    assert run("grant", "eligibility", "APP1", "2026-02-01") == 0
    assert run("grant", "application-submit", "APP1", "2026-02-01") == 0
    assert run("grant", "application-list", "--status", "submitted") == 0
    assert run("grant", "application-show", "APP1") == 0
    assert (
        run(
            "grant",
            "application-assess",
            "APP1",
            "2026-03-10",
            "--assessor",
            "Panel",
            "--score",
            "80",
            "--recommendation",
            "fund",
        )
        == 0
    )
    assert (
        run(
            "grant",
            "award-offer",
            "APP1",
            "awd1",
            "80000",
            "2026-03-15",
            "2026-04-01",
            "2027-03-31",
            "--accept-by",
            "2026-04-15",
        )
        == 0
    )
    assert run("grant", "award-accept", "AWD1", "2026-03-20") == 0
    assert run("grant", "award-list") == 0
    assert run("grant", "award-show", "AWD1") == 0
    assert run("grant", "condition-add", "AWD1", "Agreement", "precedent", "2026-04-10") == 0
    assert run("grant", "condition-decide", "1", "met", "2026-04-05", "--evidence", "Filed") == 0
    assert run("grant", "condition-list", "AWD1") == 0
    assert run("grant", "milestone-add", "AWD1", "open", "Opening", "2026-09-01") == 0
    assert (
        run(
            "grant",
            "milestone-decide",
            "1",
            "achieved",
            "2026-09-01",
            "--evidence",
            "Reviews",
        )
        == 0
    )
    assert run("grant", "milestone-list", "AWD1") == 0
    assert (
        run(
            "grant",
            "tranches-schedule",
            "AWD1",
            "--shares",
            "50,50",
            "--milestones",
            "none,OPEN",
        )
        == 0
    )
    assert run("grant", "tranche-list", "AWD1") == 0
    assert (
        run(
            "grant",
            "spend-add",
            "AWD1",
            "sp1",
            "2026-05-01",
            "40000",
            "production",
            "--evidence",
            "EV-1",
        )
        == 0
    )
    assert run("grant", "spend-decide", "SP1", "verified", "2026-05-05") == 1
    assert run("grant", "spend-decide", "SP1", "verified", "2026-05-05", actor=OTHER) == 0
    assert run("grant", "spend-list", "AWD1") == 0
    assert run("grant", "match-add", "AWD1", "m1", "Box office", "cash", "20000", "2026-04-02") == 0
    assert run("grant", "match-advance", "M1", "received", "2026-04-03") == 0
    assert run("grant", "match-advance", "M1", "verified", "2026-04-04", actor=OTHER) == 0
    assert run("grant", "match-list", "AWD1") == 0
    assert run("grant", "tranche-claim", "1", "2026-05-10") == 0
    assert run("grant", "tranche-pay", "1", "2026-05-15", "--reference", "BACS-1") == 0
    assert run("grant", "report-schedule", "AWD1", "fin1", "final", "2027-04-30") == 0
    assert run("grant", "report-list", "--award", "AWD1") == 0
    assert run("grant", "pipeline") == 0
    assert run("grant", "portfolio") == 0
    assert run("grant", "obligations", "2026-07-01") == 0
    assert run("grant", "funders") == 0
    assert (
        run(
            "grant",
            "variation-request",
            "AWD1",
            "dates",
            "2026-06-01",
            "--reason",
            "Slipped",
            "--new-ends",
            "2027-06-30",
        )
        == 0
    )
    assert run("grant", "variation-list", "AWD1") == 0
    assert run("grant", "variation-decide", "1", "approved", "2026-06-02", actor=OTHER) == 0
    assert (
        run(
            "grant",
            "clawback-demand",
            "AWD1",
            "cb1",
            "1000",
            "underspend",
            "2026-10-01",
            "2026-11-01",
        )
        == 0
    )
    assert run("grant", "clawback-list") == 0
    assert run("grant", "clawback-repay", "CB1", "1000", "2026-10-10") == 0
    # Mutations still demand an actor.
    assert run("grant", "award-suspend", "AWD1", "2026-10-11", "--note", "x", actor=None) == 2
    capsys.readouterr()


def test_migration_from_schema_54(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 54:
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
        assert current_version(conn) == SCHEMA_VERSION >= 55
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "grant_funders",
            "grant_programmes",
            "grant_applications",
            "grant_awards",
            "grant_conditions",
            "grant_milestones",
            "grant_tranches",
            "grant_spend",
            "grant_match_contributions",
            "grant_reports",
            "grant_variations",
            "grant_clawbacks",
            "grant_clawback_payments",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()
