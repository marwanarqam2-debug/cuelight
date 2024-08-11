"""Agents: agencies, representation, engagements, commission statements."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import agents, people, portability
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

ISSUER = "Devon Director"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    people.add_person(conn, ACTOR, code="ada", name="Ada Actor", email="ada@example.com")
    people.add_person(conn, ACTOR, code="ben", name="Ben Baritone", email="ben@example.com")
    return conn


def agency(conn: sqlite3.Connection, code: str = "stars") -> dict:
    return agents.add_agency(
        conn,
        ACTOR,
        code=code,
        name=f"Agency {code.upper()}",
        contact_email=f"{code}@example.com",
    )


def agent(conn: sqlite3.Connection, code: str = "amy", agency_code: str = "STARS") -> dict:
    return agents.add_agent(
        conn,
        ACTOR,
        code=code,
        agency_code=agency_code,
        name=f"Agent {code.upper()}",
        email=f"{code}@example.com",
    )


def agreement(conn: sqlite3.Connection, code: str = "agr1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "agent_code": "AMY",
        "artist_code": "ADA",
        "scope": "stage",
        "commission_bp": 1000,  # 10%
        "starts_on": "2026-01-01",
        "ends_on": "2027-12-31",
    }
    values.update(overrides)
    return agents.add_agreement(conn, ACTOR, **values)  # type: ignore[arg-type]


def engagement(conn: sqlite3.Connection, code: str = "eng1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "agreement_code": "AGR1",
        "title": "Hamlet, title role",
        "engager": "Grand Theatre",
        "scope": "stage",
        "booked_on": "2026-09-01",
        "starts_on": "2026-10-01",
        "ends_on": "2026-11-15",
        "fee_cents": 1_000_000,  # $10,000
    }
    values.update(overrides)
    return agents.add_engagement(conn, ACTOR, **values)  # type: ignore[arg-type]


def signed(conn: sqlite3.Connection, **agreement_overrides: object) -> dict:
    agency(conn)
    agent(conn)
    return agreement(conn, **agreement_overrides)


def completed(conn: sqlite3.Connection, code: str = "eng1", **overrides: object) -> dict:
    engagement(conn, code, **overrides)
    return agents.set_engagement_status(conn, ACTOR, code, "completed", on="2026-11-15")


# ----------------------------------------------------------------- agencies


def test_agency_and_agent_registration(house: sqlite3.Connection) -> None:
    stars = agency(house)
    assert stars["agents"] == 0
    assert stars["outstanding_cents"] == 0
    with pytest.raises(ConflictError, match="already exists"):
        agency(house)
    with pytest.raises(ValidationError):
        agents.add_agency(house, ACTOR, code="bad", name="Bad", contact_email="nope")
    amy = agent(house)
    assert amy["agency_code"] == "STARS"
    assert amy["live_agreements"] == 0
    with pytest.raises(ConflictError, match="already exists"):
        agent(house)
    with pytest.raises(ConflictError, match="already registered"):
        agents.add_agent(
            house,
            ACTOR,
            code="bob",
            agency_code="STARS",
            name="Bob",
            email="amy@example.com",
        )
    with pytest.raises(NotFoundError):
        agent(house, "bob", "NOPE")
    assert [a["code"] for a in agents.list_agents(house, agency_code="STARS")] == ["AMY"]
    assert agents.get_agency(house, "STARS")["agents"] == 1
    with pytest.raises(NotFoundError):
        agents.get_agency(house, "NOPE")
    with pytest.raises(NotFoundError):
        agents.get_agent(house, "NOPE")


def test_agency_and_agent_status_rules(house: sqlite3.Connection) -> None:
    signed(house)
    with pytest.raises(ValidationError, match="reason"):
        agents.set_agency_status(house, ACTOR, "STARS", "suspended")
    # Closing needs the live agreements terminated first.
    with pytest.raises(StateError, match="live agreement"):
        agents.set_agency_status(house, ACTOR, "STARS", "closed", reason="Folded")
    agents.set_agency_status(house, ACTOR, "STARS", "suspended", reason="Audit")
    with pytest.raises(StateError, match="already suspended"):
        agents.set_agency_status(house, ACTOR, "STARS", "suspended", reason="Again")
    # A suspended agency signs and books nothing.
    agent(house, "bob")
    with pytest.raises(StateError, match="agency STARS is suspended"):
        agreement(house, "agr2", agent_code="BOB", artist_code="BEN")
    with pytest.raises(StateError, match="agency STARS is suspended"):
        engagement(house)
    agents.set_agency_status(house, ACTOR, "STARS", "active")
    agents.set_agent_status(house, ACTOR, "AMY", "suspended", reason="Leave")
    with pytest.raises(StateError, match="agent AMY is suspended"):
        agreement(house, "agr2", artist_code="BEN")
    agents.set_agent_status(house, ACTOR, "AMY", "active")
    agents.terminate_agreement(house, ACTOR, "AGR1", on="2026-06-30", reason="Parted")
    assert (
        agents.set_agency_status(house, ACTOR, "STARS", "closed", reason="Folded")["status"]
        == "closed"
    )
    with pytest.raises(StateError, match="is closed"):
        agents.set_agency_status(house, ACTOR, "STARS", "active")
    with pytest.raises(StateError, match="is closed"):
        agent(house, "cat")
    agents.set_agent_status(house, ACTOR, "AMY", "left", reason="Moved on")
    with pytest.raises(StateError, match="has left"):
        agents.set_agent_status(house, ACTOR, "AMY", "active")


# --------------------------------------------------------------- agreements


def test_agreement_exclusivity_conflicts(house: sqlite3.Connection) -> None:
    agency(house)
    agent(house)
    agent(house, "bob")
    first = agreement(house)  # ADA, stage, exclusive, 2026-2027
    assert first["exclusive"] is True
    assert first["commission_bp"] == 1000
    # Same artist, same scope, overlapping: refused.
    with pytest.raises(ConflictError, match="already exclusively represented"):
        agreement(house, "agr2", agent_code="BOB")
    # An 'all' agreement collides with the stage one too.
    with pytest.raises(ConflictError, match="already exclusively represented"):
        agreement(house, "agr2", agent_code="BOB", scope="all")
    # A different scope sits happily alongside.
    screen = agreement(house, "agr2", agent_code="BOB", scope="screen")
    assert screen["scope"] == "screen"
    # Non-exclusive never collides.
    spare = agreement(house, "agr3", agent_code="BOB", exclusive=False)
    assert spare["exclusive"] is False
    # A different artist is unaffected.
    agreement(house, "agr4", artist_code="BEN")
    # After the first agreement ends, a successor may start.
    successor = agreement(house, "agr5", agent_code="BOB", starts_on="2028-01-01", ends_on=None)
    assert successor["ends_on"] is None
    assert agents.scopes_overlap("all", "voice") is True
    assert agents.scopes_overlap("stage", "screen") is False
    assert agents.scopes_overlap("voice", "voice") is True


def test_agreement_validation_and_views(house: sqlite3.Connection) -> None:
    agency(house)
    agent(house)
    with pytest.raises(ValidationError, match="must not precede"):
        agreement(house, starts_on="2026-06-01", ends_on="2026-01-01")
    with pytest.raises(ValidationError):
        agreement(house, commission_bp=5001)  # over the 50% cap
    with pytest.raises(ValidationError):
        agreement(house, commission_bp=0)
    with pytest.raises(ValidationError):
        agreement(house, scope="radio")
    with pytest.raises(NotFoundError):
        agreement(house, artist_code="NOPE")
    signed_agreement = agreement(house)
    assert signed_agreement["engagements"] == 0
    view = agents.get_agreement(house, "AGR1", as_of="2026-06-01")
    assert view["in_force"] is True
    assert view["days_left"] > 0
    assert agents.get_agreement(house, "AGR1", as_of="2025-06-01")["in_force"] is False
    assert [a["code"] for a in agents.list_agreements(house, artist_code="ADA")] == ["AGR1"]
    assert [a["code"] for a in agents.list_agreements(house, agency_code="STARS")] == ["AGR1"]
    with pytest.raises(ConflictError, match="already exists"):
        agreement(house, artist_code="BEN")
    with pytest.raises(NotFoundError):
        agents.get_agreement(house, "NOPE")


def test_agreement_termination_rules(house: sqlite3.Connection) -> None:
    signed(house)
    with pytest.raises(ValidationError, match="before it starts"):
        agents.terminate_agreement(house, ACTOR, "AGR1", on="2025-12-31", reason="Early")
    done = agents.terminate_agreement(
        house, ACTOR, "AGR1", on="2026-06-30", reason="Artist moved agencies"
    )
    assert done["status"] == "terminated"
    assert done["terminated_on"] == "2026-06-30"
    with pytest.raises(StateError, match="is terminated"):
        agents.terminate_agreement(house, ACTOR, "AGR1", on="2026-07-01", reason="Again")
    # Termination frees exclusivity from the termination date onward.
    agent(house, "bob")
    fresh = agreement(house, "agr2", agent_code="BOB", starts_on="2026-07-01", ends_on=None)
    assert fresh["status"] == "active"


# -------------------------------------------------------------- engagements


def test_commission_arithmetic_exact_cents(house: sqlite3.Connection) -> None:
    # 12.5% commission, 20% VAT on commission, 5% withholding.
    signed(house, commission_bp=1250, vat_bp=2000, withholding_bp=500)
    booked = engagement(house, fee_cents=999_999)
    # commission = round_half_up(999999 * 12.5%) = 125000
    assert booked["commission_cents"] == 125_000
    assert booked["vat_cents"] == 25_000
    assert booked["withholding_cents"] == 6_250
    assert booked["total_due_cents"] == 125_000 + 25_000 - 6_250
    assert booked["artist_net_cents"] == 999_999 - 125_000
    assert booked["runoff"] is False
    breakdown = agents.commission_breakdown(101, 1000, 0, 0)
    assert breakdown["commission_cents"] == 10  # 10.1 rounds down
    assert agents.commission_breakdown(105, 1000, 0, 0)["commission_cents"] == 11
    view = agents.get_agreement(house, "AGR1")
    assert view["fee_cents"] == 999_999
    assert view["commission_cents"] == 125_000
    assert agents.get_agent(house, "AMY")["commission_cents"] == 125_000


def test_engagement_scope_and_term_gates(house: sqlite3.Connection) -> None:
    signed(house)  # stage only, 2026-01-01..2027-12-31
    with pytest.raises(ConflictError, match="covers stage, not screen"):
        engagement(house, scope="screen")
    with pytest.raises(ConflictError, match="before agreement"):
        engagement(house, booked_on="2025-12-15")
    with pytest.raises(ConflictError, match="after agreement"):
        engagement(
            house,
            booked_on="2028-01-15",
            starts_on="2028-02-01",
            ends_on="2028-03-01",
        )
    with pytest.raises(ValidationError, match="must not precede"):
        engagement(house, starts_on="2026-11-01", ends_on="2026-10-01")
    with pytest.raises(ValidationError, match="booked by the day it ends"):
        engagement(house, booked_on="2026-12-01")
    with pytest.raises(ConflictError, match="already exists"):
        engagement(house)
        engagement(house)
    booked = engagement(house, "eng2")
    assert booked["statement_code"] is None
    assert [e["code"] for e in agents.list_engagements(house, artist_code="ADA")] == [
        "ENG1",
        "ENG2",
    ]
    with pytest.raises(NotFoundError):
        agents.get_engagement(house, "NOPE")


def test_runoff_commission_after_termination(house: sqlite3.Connection) -> None:
    signed(house, runoff_days=180)
    # Booked in June, plays in October: normal while agreement lives.
    early = engagement(
        house,
        "eng1",
        booked_on="2026-06-01",
        starts_on="2026-10-01",
        ends_on="2026-11-15",
    )
    assert early["runoff"] is False
    agents.terminate_agreement(house, ACTOR, "AGR1", on="2026-06-30", reason="Parted")
    # The October run is now run-off commission for the old agent.
    view = agents.get_agreement(house, "AGR1")
    assert view["runoff_commission_cents"] == 0  # flagged at booking time
    # A late-recorded booking from before termination, starting inside
    # the 180-day window (to 2026-12-27), is accepted as run-off.
    late = engagement(
        house,
        "eng2",
        booked_on="2026-06-15",
        starts_on="2026-12-01",
        ends_on="2026-12-20",
    )
    assert late["runoff"] is True
    assert late["commission_cents"] == 100_000
    # Booked after termination: no commission here.
    with pytest.raises(ConflictError, match=r"booked after|terminated"):
        engagement(
            house,
            "eng3",
            booked_on="2026-07-15",
            starts_on="2026-09-01",
            ends_on="2026-09-30",
        )
    # Booked before, but starting beyond the run-off window: refused.
    with pytest.raises(ConflictError, match="run-off window"):
        engagement(
            house,
            "eng3",
            booked_on="2026-06-15",
            starts_on="2027-03-01",
            ends_on="2027-03-31",
        )
    view = agents.get_agreement(house, "AGR1")
    assert view["runoff_commission_cents"] == 100_000
    assert view["engagements"] == 2


def test_engagement_completion_and_cancellation(house: sqlite3.Connection) -> None:
    signed(house)
    engagement(house)
    with pytest.raises(ValidationError, match="needs the date"):
        agents.set_engagement_status(house, ACTOR, "ENG1", "completed")
    with pytest.raises(ValidationError, match="before it starts"):
        agents.set_engagement_status(house, ACTOR, "ENG1", "completed", on="2026-09-15")
    done = agents.set_engagement_status(house, ACTOR, "ENG1", "completed", on="2026-11-15")
    assert done["status"] == "completed"
    with pytest.raises(StateError, match="is completed"):
        agents.set_engagement_status(house, ACTOR, "ENG1", "cancelled", reason="Too late")
    engagement(house, "eng2", booked_on="2026-09-05")
    with pytest.raises(ValidationError, match="needs a reason"):
        agents.set_engagement_status(house, ACTOR, "ENG2", "cancelled")
    cancelled = agents.set_engagement_status(
        house, ACTOR, "ENG2", "cancelled", reason="Production postponed"
    )
    assert cancelled["status"] == "cancelled"
    # Cancelled work leaves the agreement totals.
    view = agents.get_agreement(house, "AGR1")
    assert view["fee_cents"] == 1_000_000
    assert view["engagements"] == 2


# --------------------------------------------------------------- statements


def test_statement_lifecycle_and_payments(house: sqlite3.Connection) -> None:
    signed(house, vat_bp=2000)
    completed(house, "eng1")  # fee $10,000, commission $1,000, VAT $200
    completed(
        house,
        "eng2",
        booked_on="2026-09-10",
        fee_cents=500_000,
        starts_on="2026-10-05",
        ends_on="2026-10-20",
    )
    engagement(house, "eng3", booked_on="2026-09-12")  # still booked: excluded
    statement = agents.create_statement(
        house,
        ACTOR,
        code="stmt1",
        agency_code="STARS",
        period_from_on="2026-09-01",
        period_to_on="2026-09-30",
    )
    assert statement["status"] == "draft"
    assert statement["line_count"] == 2
    assert statement["fee_cents"] == 1_500_000
    assert statement["commission_cents"] == 150_000
    assert statement["vat_cents"] == 30_000
    assert statement["total_due_cents"] == 180_000
    assert statement["outstanding_cents"] == 180_000
    # The same engagements cannot be statemented twice.
    with pytest.raises(StateError, match="no completed, unstatemented"):
        agents.create_statement(
            house,
            ACTOR,
            code="stmt2",
            agency_code="STARS",
            period_from_on="2026-09-01",
            period_to_on="2026-09-30",
        )
    with pytest.raises(ConflictError, match="already exists"):
        agents.create_statement(
            house,
            ACTOR,
            code="stmt1",
            agency_code="STARS",
            period_from_on="2026-10-01",
            period_to_on="2026-10-31",
        )
    # Payments need an issued statement; the creator cannot issue.
    with pytest.raises(StateError, match="only an issued statement"):
        agents.record_payment(
            house,
            ACTOR,
            code="pay1",
            statement_code="STMT1",
            paid_on="2026-12-01",
            amount_cents=100_000,
        )
    with pytest.raises(ConflictError, match="cannot issue"):
        agents.issue_statement(house, ACTOR, "STMT1", on="2026-12-01")
    issued = agents.issue_statement(house, ISSUER, "STMT1", on="2026-12-01")
    assert issued["status"] == "issued"
    assert issued["issued_by"] == ISSUER
    with pytest.raises(StateError, match="is issued"):
        agents.issue_statement(house, ISSUER, "STMT1", on="2026-12-02")
    # An issued statement locks its engagements.
    with pytest.raises(StateError, match="is completed"):
        agents.set_engagement_status(house, ACTOR, "ENG1", "cancelled", reason="No")
    with pytest.raises(ValidationError, match="predate the issue"):
        agents.record_payment(
            house,
            ACTOR,
            code="pay1",
            statement_code="STMT1",
            paid_on="2026-11-01",
            amount_cents=100_000,
        )
    with pytest.raises(ConflictError, match="outstanding"):
        agents.record_payment(
            house,
            ACTOR,
            code="pay1",
            statement_code="STMT1",
            paid_on="2026-12-05",
            amount_cents=180_001,
        )
    part = agents.record_payment(
        house,
        ACTOR,
        code="pay1",
        statement_code="STMT1",
        paid_on="2026-12-05",
        amount_cents=100_000,
        reference="BACS-1",
    )
    assert part["status"] == "issued"
    assert part["outstanding_cents"] == 80_000
    assert agents.get_agency(house, "STARS")["outstanding_cents"] == 80_000
    with pytest.raises(ConflictError, match="already exists"):
        agents.record_payment(
            house,
            ACTOR,
            code="pay1",
            statement_code="STMT1",
            paid_on="2026-12-06",
            amount_cents=1,
        )
    settled = agents.record_payment(
        house,
        ACTOR,
        code="pay2",
        statement_code="STMT1",
        paid_on="2026-12-20",
        amount_cents=80_000,
    )
    assert settled["status"] == "paid"
    assert settled["outstanding_cents"] == 0
    assert len(settled["payments"]) == 2
    with pytest.raises(StateError, match="is paid"):
        agents.record_payment(
            house,
            ACTOR,
            code="pay3",
            statement_code="STMT1",
            paid_on="2026-12-21",
            amount_cents=1,
        )
    with pytest.raises(StateError, match="is paid"):
        agents.void_statement(house, ACTOR, "STMT1", reason="Mistake")


def test_statement_void_frees_lines_and_cancel_retotals(
    house: sqlite3.Connection,
) -> None:
    signed(house)
    completed(house, "eng1")
    completed(
        house,
        "eng2",
        booked_on="2026-09-10",
        fee_cents=500_000,
        starts_on="2026-10-05",
        ends_on="2026-10-20",
    )
    agents.create_statement(
        house,
        ACTOR,
        code="stmt1",
        agency_code="STARS",
        period_from_on="2026-09-01",
        period_to_on="2026-09-30",
    )
    voided = agents.void_statement(house, ACTOR, "STMT1", reason="Wrong period")
    assert voided["status"] == "void"
    assert voided["line_count"] == 0
    assert voided["total_due_cents"] == 0
    # Freed engagements can be statemented again.
    again = agents.create_statement(
        house,
        ACTOR,
        code="stmt2",
        agency_code="STARS",
        period_from_on="2026-09-01",
        period_to_on="2026-09-30",
    )
    assert again["line_count"] == 2
    # Cancelling a booked engagement on a draft pulls and re-totals.
    engagement(
        house,
        "eng3",
        booked_on="2026-10-01",
        starts_on="2026-12-01",
        ends_on="2026-12-20",
        fee_cents=200_000,
    )
    agents.set_engagement_status(house, ACTOR, "ENG3", "completed", on="2026-12-20")
    draft = agents.create_statement(
        house,
        ACTOR,
        code="stmt3",
        agency_code="STARS",
        period_from_on="2026-10-01",
        period_to_on="2026-10-31",
    )
    assert draft["total_due_cents"] == 20_000
    # Completed engagements cannot cancel, so the draft keeps its line;
    # voiding is the way back.
    agents.void_statement(house, ACTOR, "STMT3", reason="Rework")
    assert agents.get_engagement(house, "ENG3")["statement_code"] is None
    with pytest.raises(NotFoundError):
        agents.get_statement(house, "NOPE")
    assert [s["code"] for s in agents.list_statements(house, status="void")] == ["STMT1", "STMT3"]


# ------------------------------------------------------------------ reports


def test_reports(house: sqlite3.Connection) -> None:
    signed(house)
    agreement(house, "agr2", artist_code="BEN", commission_bp=1500)
    completed(house, "eng1")  # ADA $10,000 fee
    completed(
        house,
        "eng2",
        agreement_code="AGR2",
        booked_on="2026-09-05",
        fee_cents=2_000_000,
        title="Opera gala",
        scope="stage",
    )
    engagement(house, "eng3", booked_on="2026-09-20", fee_cents=100_000)
    agents.set_engagement_status(house, ACTOR, "ENG3", "cancelled", reason="Cut")
    top = agents.top_earners_report(house, from_on="2026-09-01", to_on="2026-09-30")
    assert top["artist_count"] == 2
    assert top["engagements"] == 2  # cancelled excluded
    assert top["artists"][0]["artist_code"] == "BEN"
    assert top["artists"][0]["fee_cents"] == 2_000_000
    assert top["artists"][0]["commission_cents"] == 300_000
    assert top["fee_cents"] == 3_000_000
    limited = agents.top_earners_report(house, from_on="2026-09-01", to_on="2026-09-30", limit=1)
    assert len(limited["artists"]) == 1
    with pytest.raises(ValidationError, match="must not precede"):
        agents.top_earners_report(house, from_on="2026-09-30", to_on="2026-09-01")

    agents.create_statement(
        house,
        ACTOR,
        code="stmt1",
        agency_code="STARS",
        period_from_on="2026-09-01",
        period_to_on="2026-09-30",
    )
    agents.issue_statement(house, ISSUER, "STMT1", on="2026-12-01")
    agents.record_payment(
        house,
        ACTOR,
        code="pay1",
        statement_code="STMT1",
        paid_on="2026-12-05",
        amount_cents=100_000,
    )
    outstanding = agents.outstanding_report(house)
    assert outstanding["statement_count"] == 1
    assert outstanding["outstanding_cents"] == 300_000  # 400k due - 100k paid
    assert outstanding["agencies"][0]["agency_code"] == "STARS"
    assert outstanding["agencies"][0]["oldest_issued_on"] == "2026-12-01"

    expiring = agents.expiring_agreements_report(house, as_of="2027-10-01", within_days=120)
    assert expiring["agreement_count"] == 2
    assert expiring["lapsed"] == 0
    lapsed = agents.expiring_agreements_report(house, as_of="2028-02-01")
    assert lapsed["lapsed"] == 2


def test_digest(house: sqlite3.Connection) -> None:
    signed(house)
    engagement(house)  # booked, ends 2026-11-15
    digest = agents.digest(house, as_of="2026-10-01")
    assert digest["active_agencies"] == 1
    assert digest["active_agents"] == 1
    assert digest["live_agreements"] == 1
    assert digest["booked_engagements"] == 1
    assert digest["attention_count"] == 0
    # Past the end date with no completion recorded: needs attention.
    digest = agents.digest(house, as_of="2026-12-01")
    assert digest["overdue_completions"] == 1
    assert digest["attention_count"] == 1
    agents.set_engagement_status(house, ACTOR, "ENG1", "completed", on="2026-11-15")
    digest = agents.digest(house, as_of="2026-12-01")
    assert digest["unstatemented_completed"] == 1
    assert digest["unstatemented_commission_cents"] == 100_000
    agents.create_statement(
        house,
        ACTOR,
        code="stmt1",
        agency_code="STARS",
        period_from_on="2026-09-01",
        period_to_on="2026-09-30",
    )
    digest = agents.digest(house, as_of="2026-12-01")
    assert digest["draft_statements"] == 1
    assert digest["attention_count"] == 1
    agents.issue_statement(house, ISSUER, "STMT1", on="2026-12-01")
    digest = agents.digest(house, as_of="2026-12-02")
    assert digest["issued_unpaid_statements"] == 1
    assert digest["outstanding_cents"] == 100_000
    assert digest["attention_count"] == 1


def test_schema_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 76
    assert 76 in [number for number, _script in MIGRATIONS]
    assert current_version(house) == SCHEMA_VERSION
    for table in (
        "artist_agencies",
        "artist_agents",
        "representation_agreements",
        "agent_engagements",
        "commission_statements",
        "commission_statement_lines",
        "agent_commission_payments",
    ):
        assert table in portability.EXPORT_TABLES
    signed(house)
    completed(house)
    agents.create_statement(
        house,
        ACTOR,
        code="stmt1",
        agency_code="STARS",
        period_from_on="2026-09-01",
        period_to_on="2026-09-30",
    )
    target = tmp_path / "export.json"
    portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert payload["tables"]["representation_agreements"][0]["code"] == "AGR1"
    assert payload["tables"]["commission_statement_lines"][0]["commission_cents"] == (100_000)


# --------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("person", "add", "ada", "Ada Actor", "ada@example.com") == 0
    capsys.readouterr()
    assert (
        run("agents", "agency-add", "stars", "Star Agency", "--contact-email", "stars@example.com")
        == 0
    )
    assert "Agency STARS" in capsys.readouterr().out
    assert run("agents", "agencies") == 0
    assert "Star Agency" in capsys.readouterr().out
    assert run("agents", "agency-show", "STARS") == 0
    capsys.readouterr()
    assert run("agents", "agent-add", "amy", "STARS", "Amy Agent", "amy@example.com") == 0
    assert "Agent AMY" in capsys.readouterr().out
    assert run("agents", "agent-list", "--agency", "STARS") == 0
    capsys.readouterr()
    assert run("agents", "agent-show", "AMY") == 0
    capsys.readouterr()
    assert (
        run(
            "agents",
            "agreement-add",
            "agr1",
            "AMY",
            "ADA",
            "stage",
            "10",
            "2026-01-01",
            "--ends-on",
            "2027-12-31",
            "--vat-percent",
            "20",
        )
        == 0
    )
    assert "represents ADA for stage at 10.00%" in capsys.readouterr().out
    # A second exclusive stage agreement for Ada is a negative answer.
    assert run("agents", "agreement-add", "agr2", "AMY", "ADA", "stage", "10", "2026-06-01") == 1
    capsys.readouterr()
    assert run("agents", "agreements", "--artist", "ADA", "--as-of", "2026-06-01") == 0
    capsys.readouterr()
    assert run("agents", "agreement-show", "AGR1", "--as-of", "2026-06-01") == 0
    capsys.readouterr()
    assert (
        run(
            "agents",
            "engagement-add",
            "eng1",
            "AGR1",
            "Hamlet title role",
            "Grand Theatre",
            "stage",
            "2026-09-01",
            "2026-10-01",
            "2026-11-15",
            "10000",
        )
        == 0
    )
    assert "commission $1000.00, due $1200.00" in capsys.readouterr().out
    assert run("agents", "engagements", "--artist", "ADA") == 0
    capsys.readouterr()
    assert run("agents", "engagement-show", "ENG1") == 0
    assert "VAT $200.00" in capsys.readouterr().out
    assert run("agents", "engagement-complete", "ENG1", "2026-11-15") == 0
    assert "completed" in capsys.readouterr().out
    assert run("agents", "statement-add", "stmt1", "STARS", "2026-09-01", "2026-09-30") == 0
    assert "$1200.00 due" in capsys.readouterr().out
    assert run("agents", "statements", "--agency", "STARS") == 0
    capsys.readouterr()
    assert run("agents", "statement-show", "STMT1") == 0
    assert "ENG1" in capsys.readouterr().out
    # The drafter cannot issue; a second person can.
    assert run("agents", "statement-issue", "STMT1", "2026-12-01") == 1
    capsys.readouterr()
    assert run("agents", "statement-issue", "STMT1", "2026-12-01", actor=ISSUER) == 0
    assert "issued by Devon Director" in capsys.readouterr().out
    # Outstanding money is a negative answer.
    assert run("agents", "outstanding") == 1
    assert "$1200.00 outstanding" in capsys.readouterr().out
    assert (
        run("agents", "payment-add", "pay1", "STMT1", "2026-12-05", "1200", "--reference", "BACS-1")
        == 0
    )
    assert "$0.00 outstanding (paid)" in capsys.readouterr().out
    assert run("agents", "outstanding") == 0
    capsys.readouterr()
    assert run("agents", "top-earners", "2026-09-01", "2026-09-30") == 0
    assert "Ada Actor" in capsys.readouterr().out
    assert run("agents", "expiring", "2027-10-01", "--within-days", "120") == 0
    capsys.readouterr()
    assert run("agents", "digest", "2026-12-10") == 0
    capsys.readouterr()
    assert (
        run(
            "agents",
            "engagement-add",
            "eng2",
            "AGR1",
            "Panto",
            "Grand",
            "stage",
            "2026-09-10",
            "2026-12-01",
            "2026-12-20",
            "500",
        )
        == 0
    )
    capsys.readouterr()
    assert run("agents", "engagement-cancel", "ENG2", "Production postponed") == 0
    capsys.readouterr()
    assert run("agents", "agreement-terminate", "AGR1", "2026-12-31", "Parted ways") == 0
    assert "runs off" in capsys.readouterr().out
    assert run("agents", "agreement-show", "AGR1") == 0
    assert "Terminated 2026-12-31" in capsys.readouterr().out
    assert run("agents", "agent-status", "AMY", "suspended", "--reason", "Leave") == 0
    capsys.readouterr()
    assert run("agents", "agency-status", "STARS", "closed", "--reason", "Folded") == 0
    capsys.readouterr()
    assert run("--json", "agents", "statement-show", "STMT1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "paid"
    assert run("agents", "statement-show", "NOPE") == 1
    capsys.readouterr()
    # Mutations without an actor are unusable input (exit 2).
    assert run("agents", "agency-add", "new", "New Agency", actor=None) == 2
    capsys.readouterr()
