"""Venue licensing: licences, conditions, renewals, notices, gate."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import boxoffice, licensing
from cuelight.db import SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    return conn


def premises(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": "prem1",
        "venue_code": "GRAND",
        "kind": "premises",
        "authority": "City Council",
        "holder_name": "Grand Theatre Trust",
        "applied_on": "2026-01-05",
        "capacity_limit": 400,
        "opens_at": "09:00",
        "closes_at": "23:00",
        "fee_due_cents": 120_000,
    }
    values.update(overrides)
    return licensing.apply_licence(conn, ACTOR, **values)  # type: ignore[arg-type]


def granted(conn: sqlite3.Connection, **overrides: object) -> dict:
    licence = premises(conn, **overrides)
    if int(licence["fee_due_cents"]) > 0:
        licensing.pay_fee(
            conn,
            ACTOR,
            str(licence["code"]),
            kind="initial",
            amount_cents=int(licence["fee_due_cents"]),
            paid_on="2026-01-06",
            reference="FEE-1",
        )
    return licensing.grant_licence(
        conn,
        ACTOR,
        str(licence["code"]),
        granted_on="2026-02-01",
        expires_on="2027-01-31",
        licence_number="PL-2026-001",
    )


def test_apply_grant_and_fee_gate(house: sqlite3.Connection) -> None:
    licence = premises(house)
    assert licence["status"] == "applied"
    assert licence["fee_outstanding_cents"] == 120_000
    with pytest.raises(ConflictError):  # code is taken
        premises(house)
    with pytest.raises(StateError):  # fee unpaid blocks the grant
        licensing.grant_licence(
            house,
            ACTOR,
            "PREM1",
            granted_on="2026-02-01",
            expires_on="2027-01-31",
            licence_number="PL-1",
        )
    with pytest.raises(ValidationError):  # overpayment refused
        licensing.pay_fee(
            house,
            ACTOR,
            "PREM1",
            kind="initial",
            amount_cents=120_001,
            paid_on="2026-01-06",
        )
    part = licensing.pay_fee(
        house,
        ACTOR,
        "PREM1",
        kind="initial",
        amount_cents=20_000,
        paid_on="2026-01-06",
    )
    assert part["fee_outstanding_cents"] == 100_000
    licensing.pay_fee(
        house,
        ACTOR,
        "PREM1",
        kind="initial",
        amount_cents=100_000,
        paid_on="2026-01-07",
        reference="FEE-2",
    )
    with pytest.raises(ValidationError):  # a number is required
        licensing.grant_licence(
            house,
            ACTOR,
            "PREM1",
            granted_on="2026-02-01",
            expires_on="2027-01-31",
        )
    live = licensing.grant_licence(
        house,
        ACTOR,
        "PREM1",
        granted_on="2026-02-01",
        expires_on="2027-01-31",
        licence_number="PL-2026-001",
    )
    assert live["status"] == "active"
    assert live["current_term_starts_on"] == "2026-02-01"
    with pytest.raises(StateError):  # already granted
        licensing.grant_licence(
            house,
            ACTOR,
            "PREM1",
            granted_on="2026-02-02",
            expires_on="2027-01-31",
            licence_number="PL-2",
        )


def test_apply_validation(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # unknown kind
        premises(house, code="x1", kind="casino")
    with pytest.raises(NotFoundError):  # unknown venue
        premises(house, code="x2", venue_code="NOWHERE")
    with pytest.raises(ValidationError):  # closes before opens
        premises(house, code="x3", closes_at="08:00")
    with pytest.raises(ValidationError):  # half an hours pair
        premises(house, code="x4", closes_at=None)
    late = premises(
        house,
        code="late1",
        kind="late_night",
        opens_at="23:00",
        closes_at="02:00",
        closes_next_day=True,
        fee_due_cents=0,
    )
    assert late["closes_next_day"] is True
    with pytest.raises(NotFoundError):
        licensing.get_licence(house, "NOPE")
    listed = licensing.list_licences(house, venue_code="GRAND", kind="late_night")
    assert [row["code"] for row in listed] == ["LATE1"]


def test_exclusive_kinds_cannot_overlap(house: sqlite3.Connection) -> None:
    granted(house)
    rival = premises(house, code="prem2", fee_due_cents=0)
    assert rival["status"] == "applied"
    with pytest.raises(ConflictError):  # same venue, kind and term
        licensing.grant_licence(
            house,
            ACTOR,
            "PREM2",
            granted_on="2026-06-01",
            expires_on="2027-05-31",
            licence_number="PL-2026-002",
        )
    after = licensing.grant_licence(
        house,
        ACTOR,
        "PREM2",
        granted_on="2027-02-01",
        expires_on="2028-01-31",
        licence_number="PL-2026-002",
    )
    assert after["status"] == "active"
    # Pyrotechnics permits are per-production and may overlap.
    for code in ("pyro1", "pyro2"):
        premises(house, code=code, kind="pyrotechnics", fee_due_cents=0)
        licensing.grant_licence(
            house,
            ACTOR,
            code.upper(),
            granted_on="2026-10-01",
            expires_on="2026-10-31",
            licence_number=f"PY-{code}",
        )
    # Licence numbers are unique per authority.
    premises(house, code="alc1", kind="alcohol", fee_due_cents=0)
    with pytest.raises(ConflictError):
        licensing.grant_licence(
            house,
            ACTOR,
            "ALC1",
            granted_on="2026-02-01",
            expires_on="2027-01-31",
            licence_number="PL-2026-001",
        )


def test_licence_status_machine(house: sqlite3.Connection) -> None:
    granted(house)
    with pytest.raises(StateError):  # cannot refuse a live licence
        licensing.refuse_licence(house, ACTOR, "PREM1", on="2026-03-01", note="No")
    suspended = licensing.suspend_licence(
        house, ACTOR, "PREM1", on="2026-03-01", note="Noise complaints"
    )
    assert suspended["status"] == "suspended"
    gate = licensing.gate_report(house, "GRAND", on="2026-03-05")
    assert gate["may_host"] is False
    assert gate["blockers"][0]["code"] == "premises_suspended"
    reinstated = licensing.reinstate_licence(
        house, ACTOR, "PREM1", on="2026-03-10", note="Limiter fitted"
    )
    assert reinstated["status"] == "active"
    licensing.suspend_licence(house, ACTOR, "PREM1", on="2026-04-01", note="Again")
    with pytest.raises(StateError):  # term has run out
        licensing.reinstate_licence(house, ACTOR, "PREM1", on="2027-02-05", note="Too late")
    surrendered = licensing.surrender_licence(
        house, ACTOR, "PREM1", on="2026-04-02", note="Handed back"
    )
    assert surrendered["status"] == "surrendered"
    with pytest.raises(StateError):
        licensing.revoke_licence(house, ACTOR, "PREM1", on="2026-04-03", note="Gone")

    premises(house, code="food1", kind="food_hygiene", fee_due_cents=0)
    refused = licensing.refuse_licence(
        house, ACTOR, "FOOD1", on="2026-02-01", note="Kitchen not ready"
    )
    assert refused["status"] == "refused"
    with pytest.raises(StateError):  # no fee payable on a refusal
        licensing.pay_fee(
            house,
            ACTOR,
            "FOOD1",
            kind="initial",
            amount_cents=100,
            paid_on="2026-02-02",
        )


def test_conditions_lifecycle(house: sqlite3.Connection) -> None:
    granted(house)
    condition = licensing.add_condition(
        house,
        ACTOR,
        "PREM1",
        kind="noise",
        title="Noise limiter calibrated quarterly",
        due_on="2026-05-01",
    )
    assert condition["status"] == "open"
    overdue = licensing.list_conditions(house, licence_code="PREM1", on="2026-05-02")
    assert overdue[0]["overdue"] is True
    with pytest.raises(ValidationError):  # evidence is required
        licensing.meet_condition(house, ACTOR, int(condition["id"]), on="2026-05-03", evidence=" ")
    met = licensing.meet_condition(
        house,
        ACTOR,
        int(condition["id"]),
        on="2026-05-03",
        evidence="Calibration certificate CAL-9",
    )
    assert met["status"] == "met"
    breached = licensing.breach_condition(
        house,
        ACTOR,
        int(condition["id"]),
        on="2026-06-01",
        note="Limiter bypassed during a gig",
    )
    assert breached["status"] == "breached"
    gate = licensing.gate_report(house, "GRAND", on="2026-06-02")
    assert gate["may_host"] is False
    assert any(b["code"] == "condition_breached" for b in gate["blockers"])
    remedied = licensing.meet_condition(
        house,
        ACTOR,
        int(condition["id"]),
        on="2026-06-03",
        evidence="Limiter resealed, seal S-44",
    )
    assert remedied["status"] == "met"
    other = licensing.add_condition(
        house, ACTOR, "PREM1", kind="staffing", title="Two door staff after 22:00"
    )
    waived = licensing.waive_condition(
        house,
        ACTOR,
        int(other["id"]),
        on="2026-06-04",
        note="Covered by the alcohol licence conditions",
    )
    assert waived["status"] == "waived"
    with pytest.raises(StateError):
        licensing.waive_condition(house, ACTOR, int(other["id"]), on="2026-06-05", note="Again")
    with pytest.raises(NotFoundError):
        licensing.meet_condition(house, ACTOR, 999, on="2026-06-05", evidence="x")


def test_renewal_rules_and_fee(house: sqlite3.Connection) -> None:
    granted(house)
    with pytest.raises(ConflictError):  # overlaps the current term
        licensing.apply_renewal(
            house,
            ACTOR,
            "PREM1",
            applied_on="2026-11-01",
            term_starts_on="2027-01-15",
            term_expires_on="2028-01-14",
            fee_due_cents=50_000,
        )
    with pytest.raises(ValidationError):  # gap over a year
        licensing.apply_renewal(
            house,
            ACTOR,
            "PREM1",
            applied_on="2026-11-01",
            term_starts_on="2028-03-01",
            term_expires_on="2029-02-28",
            fee_due_cents=50_000,
        )
    with pytest.raises(ValidationError):  # a renewal carries a fee
        licensing.apply_renewal(
            house,
            ACTOR,
            "PREM1",
            applied_on="2026-11-01",
            term_starts_on="2027-02-01",
            term_expires_on="2028-01-31",
            fee_due_cents=0,
        )
    renewal = licensing.apply_renewal(
        house,
        ACTOR,
        "PREM1",
        applied_on="2026-11-01",
        term_starts_on="2027-02-01",
        term_expires_on="2028-01-31",
        fee_due_cents=50_000,
        new_licence_number="PL-2027-001",
    )
    with pytest.raises(ConflictError):  # one pending renewal at a time
        licensing.apply_renewal(
            house,
            ACTOR,
            "PREM1",
            applied_on="2026-11-02",
            term_starts_on="2027-02-01",
            term_expires_on="2028-01-31",
            fee_due_cents=50_000,
        )
    with pytest.raises(StateError):  # fee first
        licensing.approve_renewal(house, ACTOR, int(renewal["id"]), decided_on="2026-12-01")
    with pytest.raises(ValidationError):  # fee must name its renewal
        licensing.pay_fee(
            house,
            ACTOR,
            "PREM1",
            kind="renewal",
            amount_cents=50_000,
            paid_on="2026-11-03",
        )
    licensing.pay_fee(
        house,
        ACTOR,
        "PREM1",
        kind="renewal",
        amount_cents=50_000,
        paid_on="2026-11-03",
        renewal_id=int(renewal["id"]),
        reference="REN-1",
    )
    approved = licensing.approve_renewal(house, ACTOR, int(renewal["id"]), decided_on="2026-12-01")
    assert approved["status"] == "approved"
    licence = licensing.get_licence(house, "PREM1")
    assert licence["expires_on"] == "2028-01-31"
    assert licence["current_term_starts_on"] == "2027-02-01"
    assert licence["licence_number"] == "PL-2027-001"
    # The gap-free roll-forward keeps the gate green across the seam,
    # including the tail of the old term after early approval.
    assert licensing.gate_report(house, "GRAND", on="2026-12-15")["may_host"] is True
    assert licensing.gate_report(house, "GRAND", on="2027-01-31")["may_host"] is True
    assert licensing.gate_report(house, "GRAND", on="2027-02-01")["may_host"] is True


def test_renewal_refusal_and_withdrawal(house: sqlite3.Connection) -> None:
    granted(house)
    first = licensing.apply_renewal(
        house,
        ACTOR,
        "PREM1",
        applied_on="2026-11-01",
        term_starts_on="2027-02-01",
        term_expires_on="2028-01-31",
        fee_due_cents=50_000,
    )
    refused = licensing.refuse_renewal(
        house,
        ACTOR,
        int(first["id"]),
        decided_on="2026-12-01",
        note="Unresolved noise history",
    )
    assert refused["status"] == "refused"
    second = licensing.apply_renewal(
        house,
        ACTOR,
        "PREM1",
        applied_on="2026-12-05",
        term_starts_on="2027-02-01",
        term_expires_on="2028-01-31",
        fee_due_cents=50_000,
    )
    withdrawn = licensing.withdraw_renewal(house, ACTOR, int(second["id"]), decided_on="2026-12-06")
    assert withdrawn["status"] == "withdrawn"
    assert licensing.list_renewals(house, licence_code="PREM1", status="refused")
    with pytest.raises(NotFoundError):
        licensing.approve_renewal(house, ACTOR, 999, decided_on="2026-12-07")


def test_variation_capacity_and_hours(house: sqlite3.Connection) -> None:
    granted(house)
    with pytest.raises(ValidationError):  # no change is not a variation
        licensing.apply_variation(
            house,
            ACTOR,
            "PREM1",
            kind="capacity",
            description="Same",
            applied_on="2026-03-01",
            effective_on="2026-04-01",
            proposed_capacity=400,
        )
    with pytest.raises(ValidationError):  # outside the term
        licensing.apply_variation(
            house,
            ACTOR,
            "PREM1",
            kind="capacity",
            description="Later",
            applied_on="2026-03-01",
            effective_on="2027-03-01",
            proposed_capacity=450,
        )
    variation = licensing.apply_variation(
        house,
        ACTOR,
        "PREM1",
        kind="capacity",
        description="New balcony seats",
        applied_on="2026-03-01",
        effective_on="2026-04-01",
        fee_due_cents=25_000,
        proposed_capacity=450,
    )
    with pytest.raises(ConflictError):  # one pending per kind
        licensing.apply_variation(
            house,
            ACTOR,
            "PREM1",
            kind="capacity",
            description="More",
            applied_on="2026-03-02",
            effective_on="2026-04-01",
            proposed_capacity=460,
        )
    with pytest.raises(StateError):  # fee first
        licensing.approve_variation(house, ACTOR, int(variation["id"]), decided_on="2026-03-15")
    licensing.pay_fee(
        house,
        ACTOR,
        "PREM1",
        kind="variation",
        amount_cents=25_000,
        paid_on="2026-03-03",
        variation_id=int(variation["id"]),
    )
    approved = licensing.approve_variation(
        house, ACTOR, int(variation["id"]), decided_on="2026-03-15"
    )
    assert approved["status"] == "approved"
    assert licensing.get_licence(house, "PREM1")["capacity_limit"] == 450

    hours = licensing.apply_variation(
        house,
        ACTOR,
        "PREM1",
        kind="hours",
        description="Later close",
        applied_on="2026-05-01",
        effective_on="2026-06-01",
        proposed_opens_at="09:00",
        proposed_closes_at="00:30",
        proposed_closes_next_day=True,
    )
    licensing.approve_variation(house, ACTOR, int(hours["id"]), decided_on="2026-05-20")
    licence = licensing.get_licence(house, "PREM1")
    assert licence["closes_at"] == "00:30"
    assert licence["closes_next_day"] is True

    holder = licensing.apply_variation(
        house,
        ACTOR,
        "PREM1",
        kind="holder",
        description="Trust merger",
        applied_on="2026-06-01",
        effective_on="2026-07-01",
        proposed_holder="Grand Arts Trust",
    )
    refused = licensing.refuse_variation(
        house,
        ACTOR,
        int(holder["id"]),
        decided_on="2026-06-15",
        note="Accounts not filed",
    )
    assert refused["status"] == "refused"
    assert licensing.get_licence(house, "PREM1")["holder_name"] == "Grand Theatre Trust"
    assert licensing.list_variations(house, status="approved")


def test_inspections_and_actions(house: sqlite3.Connection) -> None:
    granted(house)
    inspection = licensing.record_inspection(
        house,
        ACTOR,
        venue_code="GRAND",
        authority="City Council",
        inspector="R. Patel",
        kind="routine",
        outcome="major_issues",
        visited_on="2026-03-01",
        licence_code="PREM1",
        summary="Exit signage and alarm log",
    )
    with pytest.raises(StateError):  # major findings need tracked actions
        licensing.close_inspection(house, ACTOR, int(inspection["id"]), closed_on="2026-03-02")
    action = licensing.add_inspection_action(
        house,
        ACTOR,
        int(inspection["id"]),
        title="Repair exit sign over door B",
        severity="high",
        due_on="2026-03-15",
    )
    minor = licensing.add_inspection_action(
        house,
        ACTOR,
        int(inspection["id"]),
        title="Tidy the alarm log",
        severity="low",
        due_on="2026-03-20",
    )
    with pytest.raises(StateError):  # serious action still open
        licensing.close_inspection(house, ACTOR, int(inspection["id"]), closed_on="2026-03-10")
    overdue = licensing.list_actions(house, venue_code="GRAND", on="2026-03-16", overdue_only=True)
    assert [row["id"] for row in overdue] == [action["id"]]
    gate = licensing.gate_report(house, "GRAND", on="2026-03-16")
    assert gate["may_host"] is False
    assert any(b["code"] == "action_overdue" for b in gate["blockers"])
    done = licensing.complete_action(
        house,
        ACTOR,
        int(action["id"]),
        on="2026-03-16",
        evidence="Electrician invoice E-77, sign lit",
    )
    assert done["status"] == "completed"
    waived = licensing.waive_action(
        house,
        ACTOR,
        int(minor["id"]),
        on="2026-03-17",
        note="Log replaced wholesale",
    )
    assert waived["status"] == "waived"
    closed = licensing.close_inspection(house, ACTOR, int(inspection["id"]), closed_on="2026-03-18")
    assert closed["status"] == "closed"
    with pytest.raises(StateError):
        licensing.add_inspection_action(
            house,
            ACTOR,
            int(inspection["id"]),
            title="Late",
            severity="low",
            due_on="2026-04-01",
        )
    assert licensing.list_inspections(house, venue_code="GRAND", status="closed")


def test_enforcement_notices(house: sqlite3.Connection) -> None:
    granted(house)
    with pytest.raises(ValidationError):  # improvement needs a deadline
        licensing.issue_notice(
            house,
            ACTOR,
            venue_code="GRAND",
            kind="improvement",
            authority="Fire Service",
            reference="IMP-1",
            issued_on="2026-03-01",
            effective_on="2026-03-02",
            grounds="Alarm log gaps",
        )
    improvement = licensing.issue_notice(
        house,
        ACTOR,
        venue_code="GRAND",
        kind="improvement",
        authority="Fire Service",
        reference="IMP-1",
        issued_on="2026-03-01",
        effective_on="2026-03-02",
        grounds="Alarm log gaps",
        licence_code="PREM1",
        compliance_due_on="2026-04-01",
        required_action="Weekly alarm tests logged",
    )
    gate = licensing.gate_report(house, "GRAND", on="2026-03-10")
    assert gate["may_host"] is True
    assert any(w["code"] == "improvement_in_force" for w in gate["warnings"])
    late = licensing.gate_report(house, "GRAND", on="2026-04-02")
    assert late["may_host"] is False
    assert any(b["code"] == "improvement_overdue" for b in late["blockers"])
    lifted = licensing.lift_notice(
        house,
        ACTOR,
        int(improvement["id"]),
        on="2026-04-03",
        note="Log inspected and complete",
    )
    assert lifted["status"] == "lifted"

    prohibition = licensing.issue_notice(
        house,
        ACTOR,
        venue_code="GRAND",
        kind="prohibition",
        authority="Fire Service",
        reference="PRO-1",
        issued_on="2026-05-01",
        effective_on="2026-05-01",
        grounds="Blocked escape route",
    )
    assert licensing.gate_report(house, "GRAND", on="2026-05-02")["may_host"] is False
    appealed = licensing.appeal_notice(
        house,
        ACTOR,
        int(prohibition["id"]),
        on="2026-05-03",
        note="Appeal lodged; route was a delivery in progress",
    )
    assert appealed["status"] == "under_appeal"
    # An appeal does not suspend a prohibition.
    assert licensing.gate_report(house, "GRAND", on="2026-05-04")["may_host"] is False
    with pytest.raises(StateError):  # no clean follow-up yet
        licensing.lift_notice(
            house, ACTOR, int(prohibition["id"]), on="2026-05-05", note="Clear now"
        )
    licensing.record_inspection(
        house,
        ACTOR,
        venue_code="GRAND",
        authority="Fire Service",
        inspector="J. Osei",
        kind="follow_up",
        outcome="satisfactory",
        visited_on="2026-05-06",
        summary="Escape route clear and marked",
    )
    lifted = licensing.lift_notice(
        house,
        ACTOR,
        int(prohibition["id"]),
        on="2026-05-07",
        note="Follow-up satisfactory",
    )
    assert lifted["status"] == "lifted"
    assert licensing.gate_report(house, "GRAND", on="2026-05-08")["may_host"] is True
    with pytest.raises(ConflictError):  # references are unique
        licensing.issue_notice(
            house,
            ACTOR,
            venue_code="GRAND",
            kind="prohibition",
            authority="Fire Service",
            reference="PRO-1",
            issued_on="2026-06-01",
            effective_on="2026-06-01",
            grounds="Again",
        )
    assert licensing.list_notices(house, venue_code="GRAND", status="lifted")


def test_gate_capacity_hours_and_missing_licence(house: sqlite3.Connection) -> None:
    missing = licensing.gate_report(house, "GRAND", on="2026-03-01")
    assert missing["may_host"] is False
    assert missing["blockers"][0]["code"] == "premises_missing"
    granted(house)
    ok = licensing.gate_report(house, "GRAND", on="2026-10-01", audience=400, finish_time="22:30")
    assert ok["may_host"] is True
    assert ok["capacity_limit"] == 400
    over = licensing.gate_report(house, "GRAND", on="2026-10-01", audience=401)
    assert over["may_host"] is False
    assert any(b["code"] == "capacity_exceeded" for b in over["blockers"])
    late = licensing.gate_report(house, "GRAND", on="2026-10-01", finish_time="23:30")
    assert any(b["code"] == "past_licensed_hours" for b in late["blockers"])
    expiring = licensing.gate_report(house, "GRAND", on="2027-01-15")
    assert any(w["code"] == "licence_expiring" for w in expiring["warnings"])
    expired = licensing.gate_report(house, "GRAND", on="2027-02-01")
    assert expired["may_host"] is False
    assert any(b["code"] == "premises_not_in_force" for b in expired["blockers"])


def test_gate_counts_seats_sold(house: sqlite3.Connection) -> None:
    granted(house, capacity_limit=5)
    performance = boxoffice.add_performance(
        house,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-01T19:30",
    )
    boxoffice.set_performance_status(house, ACTOR, int(performance["id"]), "on_sale")
    boxoffice.sell(
        house,
        ACTOR,
        performance_id=int(performance["id"]),
        ticket_class_code="STANDARD",
        seat_refs=tuple(f"STALLS:A{n}" for n in range(1, 7)),
        buyer_name="Group",
        buyer_email="g@example.com",
        now="2026-09-01T10:00",
    )
    gate = licensing.gate_report(house, "GRAND", on="2026-10-01")
    assert gate["seats_sold"] == 6
    assert gate["may_host"] is False
    assert any(b["code"] == "capacity_exceeded" for b in gate["blockers"])


def test_expiry_and_fee_reports(house: sqlite3.Connection) -> None:
    granted(house)
    renewal = licensing.apply_renewal(
        house,
        ACTOR,
        "PREM1",
        applied_on="2026-11-01",
        term_starts_on="2027-02-01",
        term_expires_on="2028-01-31",
        fee_due_cents=50_000,
    )
    assert renewal["fee_outstanding_cents"] == 50_000
    horizon = licensing.expiry_report(house, on="2026-12-01", within_days=90)
    assert [row["code"] for row in horizon] == ["PREM1"]
    assert horizon[0]["days_left"] == 61
    assert horizon[0]["renewal_pending"] is True
    assert licensing.expiry_report(house, on="2026-06-01", within_days=30) == []
    ledger = licensing.fee_ledger_report(house, venue_code="GRAND", year=2026)
    assert ledger["paid_cents"] == 120_000
    assert ledger["outstanding_cents"] == 50_000
    assert ledger["rows"][0]["kind"] == "initial"


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("init") == 0
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert (
        run(
            "licensing",
            "licence-apply",
            "prem1",
            "GRAND",
            "premises",
            "City Council",
            "Grand Theatre Trust",
            "2026-01-05",
            "--capacity",
            "400",
            "--opens",
            "09:00",
            "--closes",
            "23:00",
            "--fee",
            "1200.00",
        )
        == 0
    )
    assert run("licensing", "gate", "GRAND", "2026-03-01") == 1
    assert "MAY NOT HOST" in capsys.readouterr().out
    assert run("licensing", "fee-pay", "PREM1", "initial", "1200.00", "2026-01-06") == 0
    assert (
        run(
            "licensing",
            "licence-grant",
            "PREM1",
            "2026-02-01",
            "2027-01-31",
            "--number",
            "PL-2026-001",
        )
        == 0
    )
    assert "PL-2026-001" in capsys.readouterr().out
    assert (
        run(
            "licensing",
            "condition-add",
            "PREM1",
            "noise",
            "Noise limiter calibrated",
            "--due",
            "2026-05-01",
        )
        == 0
    )
    assert (
        run(
            "licensing",
            "condition-meet",
            "1",
            "2026-04-01",
            "--note",
            "Certificate CAL-9",
        )
        == 0
    )
    assert (
        run(
            "licensing",
            "renewal-apply",
            "PREM1",
            "2026-11-01",
            "2027-02-01",
            "2028-01-31",
            "500.00",
        )
        == 0
    )
    assert (
        run(
            "licensing",
            "fee-pay",
            "PREM1",
            "renewal",
            "500.00",
            "2026-11-03",
            "--renewal",
            "1",
        )
        == 0
    )
    assert run("licensing", "renewal-approve", "1", "2026-12-01") == 0
    assert (
        run(
            "licensing",
            "variation-apply",
            "PREM1",
            "capacity",
            "New balcony",
            "2026-03-01",
            "2026-04-01",
            "--capacity",
            "450",
            "--fee",
            "250.00",
        )
        == 0
    )
    assert (
        run(
            "licensing",
            "fee-pay",
            "PREM1",
            "variation",
            "250.00",
            "2026-03-03",
            "--variation",
            "1",
        )
        == 0
    )
    assert run("licensing", "variation-approve", "1", "2026-03-15") == 0
    assert (
        run(
            "licensing",
            "inspection-record",
            "GRAND",
            "City Council",
            "R. Patel",
            "routine",
            "minor_issues",
            "2026-03-01",
            "--licence",
            "PREM1",
        )
        == 0
    )
    assert run("licensing", "action-add", "1", "Tidy the alarm log", "low", "2026-03-20") == 0
    assert run("licensing", "action-complete", "1", "2026-03-10", "--note", "Log rewritten") == 0
    assert run("licensing", "inspection-close", "1", "2026-03-11") == 0
    assert (
        run(
            "licensing",
            "notice-issue",
            "GRAND",
            "improvement",
            "Fire Service",
            "IMP-1",
            "2026-03-01",
            "2026-03-02",
            "Alarm log gaps",
            "--due",
            "2026-04-01",
        )
        == 0
    )
    assert run("licensing", "notice-lift", "1", "2026-03-20", "--note", "Log complete") == 0
    assert run("licensing", "gate", "GRAND", "2026-10-01", "--audience", "300") == 0
    assert "MAY HOST" in capsys.readouterr().out
    assert run("licensing", "licence-list", "--venue", "GRAND") == 0
    assert run("licensing", "licence-show", "PREM1") == 0
    assert run("licensing", "condition-list", "--on", "2026-10-01") == 0
    assert run("licensing", "renewal-list") == 0
    assert run("licensing", "variation-list") == 0
    assert run("licensing", "inspection-list") == 0
    assert run("licensing", "action-list", "--on", "2026-10-01") == 0
    assert run("licensing", "notice-list") == 0
    assert run("licensing", "expiry", "2027-12-01") == 0
    assert run("licensing", "fees", "--venue", "GRAND", "--year", "2026") == 0
    assert run("licensing", "licence-suspend", "PREM1", "2026-10-02", "--note", "Noise") == 0
    assert run("licensing", "licence-reinstate", "PREM1", "2026-10-09", "--note", "Limiter") == 0


def test_schema_version(house: sqlite3.Connection) -> None:
    assert current_version(house) == SCHEMA_VERSION >= 52


def test_renewal_gap_is_not_in_force(house: sqlite3.Connection) -> None:
    granted(house)
    renewal = licensing.apply_renewal(
        house,
        ACTOR,
        "PREM1",
        applied_on="2026-11-01",
        term_starts_on="2027-03-01",
        term_expires_on="2028-02-29",
        fee_due_cents=50_000,
    )
    licensing.pay_fee(
        house,
        ACTOR,
        "PREM1",
        kind="renewal",
        amount_cents=50_000,
        paid_on="2026-11-03",
        renewal_id=int(renewal["id"]),
    )
    approved = licensing.approve_renewal(house, ACTOR, int(renewal["id"]), decided_on="2026-12-01")
    assert approved["gap_from_on"] == "2027-02-01"
    assert licensing.gate_report(house, "GRAND", on="2027-01-31")["may_host"] is True
    gap = licensing.gate_report(house, "GRAND", on="2027-02-15")
    assert gap["may_host"] is False
    assert any(b["code"] == "premises_not_in_force" for b in gap["blockers"])
    assert licensing.gate_report(house, "GRAND", on="2027-03-01")["may_host"] is True


def test_filters_holder_variation_and_withdrawals(house: sqlite3.Connection) -> None:
    from cuelight import venues

    granted(house, opens_at=None, closes_at=None)
    assert licensing.list_licences(house, status="active")
    holder = licensing.apply_variation(
        house,
        ACTOR,
        "PREM1",
        kind="holder",
        description="Trust merger",
        applied_on="2026-03-01",
        effective_on="2026-04-01",
        proposed_holder="Grand Arts Trust",
    )
    licensing.approve_variation(house, ACTOR, int(holder["id"]), decided_on="2026-03-15")
    assert licensing.get_licence(house, "PREM1")["holder_name"] == "Grand Arts Trust"
    assert licensing.list_variations(house, licence_code="PREM1", status="approved")
    spare = licensing.apply_variation(
        house,
        ACTOR,
        "PREM1",
        kind="conditions",
        description="Add a dispersal condition",
        applied_on="2026-04-01",
        effective_on="2026-05-01",
        fee_due_cents=10_000,
    )
    withdrawn = licensing.withdraw_variation(
        house, ACTOR, int(spare["id"]), decided_on="2026-04-02"
    )
    assert withdrawn["status"] == "withdrawn"
    with pytest.raises(ValidationError):  # fee names the wrong licence's variation
        premises(house, code="alc1", kind="alcohol", fee_due_cents=0)
        licensing.pay_fee(
            house,
            ACTOR,
            "ALC1",
            kind="variation",
            amount_cents=100,
            paid_on="2026-04-03",
            variation_id=int(spare["id"]),
        )
    condition = licensing.add_condition(
        house,
        ACTOR,
        "PREM1",
        kind="record_keeping",
        title="Incident log kept",
        due_on="2026-04-10",
    )
    assert licensing.list_conditions(house, status="open", on="2026-04-11")[0]["overdue"]
    inspection = licensing.record_inspection(
        house,
        ACTOR,
        venue_code="GRAND",
        authority="City Council",
        inspector="R. Patel",
        kind="routine",
        outcome="minor_issues",
        visited_on="2026-04-01",
    )
    assert licensing.list_inspections(house, outcome="minor_issues")
    licensing.add_inspection_action(
        house,
        ACTOR,
        int(inspection["id"]),
        title="File the log",
        severity="low",
        due_on="2026-04-05",
    )
    assert licensing.list_actions(house, status="open", severity="low")
    gate = licensing.gate_report(house, "GRAND", on="2026-04-11", finish_time="23:30")
    assert gate["may_host"] is True  # warnings only
    codes = {warning["code"] for warning in gate["warnings"]}
    assert {"condition_overdue", "action_overdue", "hours_unset"} <= codes
    notice = licensing.issue_notice(
        house,
        ACTOR,
        venue_code="GRAND",
        kind="improvement",
        authority="City Council",
        reference="IMP-9",
        issued_on="2026-04-01",
        effective_on="2026-04-02",
        grounds="Log gaps",
        compliance_due_on="2026-05-01",
    )
    assert licensing.list_notices(house, kind="improvement")
    withdrawn_notice = licensing.withdraw_notice(
        house,
        ACTOR,
        int(notice["id"]),
        on="2026-04-03",
        note="Issued against the wrong venue",
    )
    assert withdrawn_notice["status"] == "withdrawn"
    venues.set_venue_status(house, ACTOR, "GRAND", "dark")
    dark = licensing.gate_report(house, "GRAND", on="2026-04-11")
    assert dark["may_host"] is False
    assert any(b["code"] == "venue_not_open" for b in dark["blockers"])
    assert condition["status"] == "open"
