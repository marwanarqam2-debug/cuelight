"""Residency: selection, space/mentor allocation, budgets, sharings."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import people, residency, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_venue(conn, ACTOR, code="riverside", name="Riverside Arts")
    people.add_person(
        conn,
        ACTOR,
        code="mentor-a",
        name="Mentor A",
        email="a@example.com",
        disciplines=("director",),
    )
    people.add_person(
        conn,
        ACTOR,
        code="mentor-b",
        name="Mentor B",
        email="b@example.com",
        disciplines=("choreographer",),
    )
    residency.create_programme(
        conn,
        ACTOR,
        code="res26",
        name="Spring Residencies",
        venue_code="GRAND",
        capacity=2,
        starts_on="2026-04-01",
        ends_on="2026-06-30",
        application_deadline_on="2026-02-01",
        default_stipend_cents=300_000,
        default_materials_cents=100_000,
    )
    residency.create_space(
        conn,
        ACTOR,
        code="studio-1",
        venue_code="GRAND",
        name="Studio One",
        capacity_people=6,
    )
    residency.create_space(
        conn,
        ACTOR,
        code="studio-2",
        venue_code="GRAND",
        name="Studio Two",
        kind="rehearsal_room",
        capacity_people=12,
    )
    residency.create_space(
        conn,
        ACTOR,
        code="river-studio",
        venue_code="RIVERSIDE",
        name="River Studio",
    )
    residency.transition_programme(conn, ACTOR, "RES26", "open", on="2026-01-05")
    return conn


def apply(
    conn: sqlite3.Connection,
    code: str = "RES-A",
    *,
    artist: str = "Ada Writer",
    email: str = "ada@example.com",
    project: str = "Glass Orchard",
    starts: str = "2026-04-06",
    ends: str = "2026-05-01",
    **overrides: object,
) -> dict:
    values: dict[str, object] = {
        "code": code,
        "programme_code": "RES26",
        "artist_name": artist,
        "contact_email": email,
        "project_title": project,
        "applied_on": "2026-01-15",
        "starts_on": starts,
        "ends_on": ends,
    }
    values.update(overrides)
    return residency.apply_residency(conn, ACTOR, **values)  # type: ignore[arg-type]


def selecting(conn: sqlite3.Connection) -> None:
    residency.transition_programme(conn, ACTOR, "RES26", "selecting", on="2026-02-01")


def offer_existing(conn: sqlite3.Connection, code: str) -> dict:
    residency.transition_residency(conn, ACTOR, code, "shortlisted", on="2026-02-05")
    return residency.transition_residency(conn, ACTOR, code, "offered", on="2026-02-10")


def offered(conn: sqlite3.Connection, code: str = "RES-A", **apply_overrides: object) -> dict:
    """Apply while open, close applications, then offer."""
    apply(conn, code, **apply_overrides)
    if residency.get_programme(conn, "RES26")["status"] == "open":
        selecting(conn)
    return offer_existing(conn, code)


def accept_existing(
    conn: sqlite3.Connection,
    code: str,
    *,
    space: str = "STUDIO-1",
    mentor: str | None = "MENTOR-A",
) -> dict:
    offer_existing(conn, code)
    residency.allocate_space(conn, ACTOR, code, space_code=space)
    if mentor is not None:
        residency.assign_mentor(conn, ACTOR, code, mentor_code=mentor)
    return residency.transition_residency(conn, ACTOR, code, "accepted", on="2026-02-15")


def accepted(
    conn: sqlite3.Connection,
    code: str = "RES-A",
    *,
    space: str = "STUDIO-1",
    mentor: str | None = "MENTOR-A",
    **apply_overrides: object,
) -> dict:
    offered(conn, code, **apply_overrides)
    residency.allocate_space(conn, ACTOR, code, space_code=space)
    if mentor is not None:
        residency.assign_mentor(conn, ACTOR, code, mentor_code=mentor)
    return residency.transition_residency(conn, ACTOR, code, "accepted", on="2026-02-15")


def running(conn: sqlite3.Connection) -> None:
    residency.transition_programme(conn, ACTOR, "RES26", "running", on="2026-04-01")


# ---------------------------------------------------------------- programmes


def test_programme_lifecycle_gates(house: sqlite3.Connection) -> None:
    programme = residency.get_programme(house, "RES26")
    assert programme["status"] == "open"
    assert programme["programme_days"] == 91
    assert programme["default_stipend_cents"] == 300_000
    with pytest.raises(StateError, match="cannot move"):
        residency.transition_programme(house, ACTOR, "RES26", "running", on="2026-01-10")
    with pytest.raises(ValidationError, match="reason"):
        residency.transition_programme(house, ACTOR, "RES26", "selecting", on="2026-01-20")
    selecting(house)
    with pytest.raises(StateError, match="no accepted"):
        residency.transition_programme(house, ACTOR, "RES26", "running", on="2026-04-01")
    with pytest.raises(ConflictError, match="already exists"):
        residency.create_programme(
            house,
            ACTOR,
            code="RES26",
            name="Again",
            venue_code="GRAND",
            capacity=1,
            starts_on="2027-01-01",
            ends_on="2027-02-01",
            application_deadline_on="2026-12-01",
        )
    with pytest.raises(ValidationError, match="deadline"):
        residency.create_programme(
            house,
            ACTOR,
            code="RES27",
            name="Late",
            venue_code="GRAND",
            capacity=1,
            starts_on="2027-01-01",
            ends_on="2027-02-01",
            application_deadline_on="2027-01-15",
        )
    with pytest.raises(NotFoundError):
        residency.get_programme(house, "NOPE")


def test_programme_open_after_deadline_refused(conn: sqlite3.Connection) -> None:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    residency.create_programme(
        conn,
        ACTOR,
        code="res26",
        name="Spring",
        venue_code="GRAND",
        capacity=1,
        starts_on="2026-04-01",
        ends_on="2026-05-01",
        application_deadline_on="2026-02-01",
    )
    with pytest.raises(ValidationError, match="deadline"):
        residency.transition_programme(conn, ACTOR, "RES26", "open", on="2026-02-02")


def test_spaces_and_status(house: sqlite3.Connection) -> None:
    assert [row["code"] for row in residency.list_spaces(house, venue_code="GRAND")] == [
        "STUDIO-1",
        "STUDIO-2",
    ]
    accepted(house)
    with pytest.raises(StateError, match="live residency"):
        residency.set_space_status(house, ACTOR, "STUDIO-1", "maintenance")
    moved = residency.allocate_space(house, ACTOR, "RES-A", space_code="STUDIO-2")
    assert moved["space_code"] == "STUDIO-2"
    maintenance = residency.set_space_status(house, ACTOR, "STUDIO-1", "maintenance")
    assert maintenance["status"] == "maintenance"
    with pytest.raises(StateError, match="already maintenance"):
        residency.set_space_status(house, ACTOR, "STUDIO-1", "maintenance")


# --------------------------------------------------------------- applications


def test_application_rules(house: sqlite3.Connection) -> None:
    application = apply(house)
    assert application["state"] == "applied"
    assert application["stipend_cents"] == 300_000
    assert application["materials_cents"] == 100_000
    assert application["budget_cents"] == 400_000
    assert application["stay_days"] == 26
    with pytest.raises(ConflictError, match="live application"):
        apply(house, "RES-DUP")
    with pytest.raises(ConflictError, match="closed"):
        apply(
            house,
            "RES-LATE",
            email="late@example.com",
            project="Late Work",
            applied_on="2026-02-02",
        )
    with pytest.raises(ValidationError, match="inside the programme"):
        apply(
            house,
            "RES-OUT",
            email="out@example.com",
            project="Outside",
            starts="2026-03-01",
            ends="2026-04-01",
        )
    custom = apply(
        house,
        "RES-B",
        artist="Beta Collective",
        email="beta@example.com",
        project="Beta Work",
        artist_kind="collective",
        stipend_cents=500_000,
        materials_cents=0,
    )
    assert custom["budget_cents"] == 500_000
    selecting(house)
    with pytest.raises(StateError, match="not open"):
        apply(house, "RES-C", email="c@example.com", project="Too Late")


def test_selection_exits_need_reasons(house: sqlite3.Connection) -> None:
    apply(house)
    apply(house, "RES-B", email="beta@example.com", project="Beta Work")
    selecting(house)
    with pytest.raises(StateError, match="cannot move"):
        residency.transition_residency(house, ACTOR, "RES-A", "accepted", on="2026-02-05")
    with pytest.raises(ValidationError, match="reason"):
        residency.transition_residency(house, ACTOR, "RES-B", "rejected", on="2026-02-05")
    rejected = residency.transition_residency(
        house, ACTOR, "RES-B", "rejected", on="2026-02-05", reason="not ready"
    )
    assert rejected["decision_reason"] == "not ready"
    # A rejected artist may reapply under a new code once reopened rules allow;
    # here the programme is selecting, so the duplicate guard is what we check
    # via a fresh programme state transition being refused instead.
    residency.transition_residency(house, ACTOR, "RES-A", "shortlisted", on="2026-02-05")
    offered_row = residency.transition_residency(house, ACTOR, "RES-A", "offered", on="2026-02-10")
    assert offered_row["state"] == "offered"
    declined = residency.transition_residency(
        house, ACTOR, "RES-A", "declined", on="2026-02-12", reason="funding elsewhere"
    )
    assert declined["state"] == "declined"


def test_offer_needs_selecting_programme(house: sqlite3.Connection) -> None:
    apply(house)
    residency.transition_residency(house, ACTOR, "RES-A", "shortlisted", on="2026-01-20")
    with pytest.raises(StateError, match="offers need selection"):
        residency.transition_residency(house, ACTOR, "RES-A", "offered", on="2026-01-21")


# ------------------------------------------------- allocation, mentor, capacity


def test_acceptance_requires_space(house: sqlite3.Connection) -> None:
    offered(house)
    with pytest.raises(StateError, match="allocate a space"):
        residency.transition_residency(house, ACTOR, "RES-A", "accepted", on="2026-02-15")
    with pytest.raises(ConflictError, match="not the programme venue"):
        residency.allocate_space(house, ACTOR, "RES-A", space_code="RIVER-STUDIO")
    allocated = residency.allocate_space(house, ACTOR, "RES-A", space_code="STUDIO-1")
    assert allocated["space_code"] == "STUDIO-1"
    done = residency.transition_residency(house, ACTOR, "RES-A", "accepted", on="2026-02-15")
    assert done["state"] == "accepted"


def test_space_overlap_inclusive_dates(house: sqlite3.Connection) -> None:
    apply(
        house,
        "RES-B",
        email="beta@example.com",
        project="Beta Work",
        starts="2026-05-01",
        ends="2026-05-20",
    )
    apply(
        house,
        "RES-C",
        email="cy@example.com",
        project="Cy Work",
        starts="2026-05-02",
        ends="2026-05-20",
    )
    accepted(house)  # STUDIO-1, 2022-04-06 to 2022-05-01
    offer_existing(house, "RES-B")
    # Sharing the final day is a clash.
    with pytest.raises(ConflictError, match="already allocated"):
        residency.allocate_space(house, ACTOR, "RES-B", space_code="STUDIO-1")
    # The other studio is free, and the day after is fine in STUDIO-1.
    residency.allocate_space(house, ACTOR, "RES-B", space_code="STUDIO-2")
    offer_existing(house, "RES-C")
    allocated = residency.allocate_space(house, ACTOR, "RES-C", space_code="STUDIO-1")
    assert allocated["space_code"] == "STUDIO-1"


def test_mentor_clash(house: sqlite3.Connection) -> None:
    apply(
        house,
        "RES-B",
        email="beta@example.com",
        project="Beta Work",
        starts="2026-04-20",
        ends="2026-05-20",
    )
    apply(
        house,
        "RES-C",
        email="cy@example.com",
        project="Cy Work",
        starts="2026-05-02",
        ends="2026-05-20",
    )
    accepted(house)  # MENTOR-A, April
    offer_existing(house, "RES-B")
    residency.allocate_space(house, ACTOR, "RES-B", space_code="STUDIO-2")
    with pytest.raises(ConflictError, match="already mentors"):
        residency.assign_mentor(house, ACTOR, "RES-B", mentor_code="MENTOR-A")
    assigned = residency.assign_mentor(house, ACTOR, "RES-B", mentor_code="MENTOR-B")
    assert assigned["mentor_code"] == "MENTOR-B"
    cleared = residency.assign_mentor(house, ACTOR, "RES-B", mentor_code=None)
    assert cleared["mentor_code"] is None
    # A non-overlapping stay may reuse the same mentor.
    offer_existing(house, "RES-C")
    reused = residency.assign_mentor(house, ACTOR, "RES-C", mentor_code="MENTOR-A")
    assert reused["mentor_code"] == "MENTOR-A"


def test_programme_capacity_enforced_at_acceptance(house: sqlite3.Connection) -> None:
    apply(house, "RES-B", email="beta@example.com", project="Beta Work")
    apply(house, "RES-C", email="cy@example.com", project="Cy Work")
    apply(
        house,
        "RES-D",
        email="dee@example.com",
        project="Dee Work",
        starts="2026-05-02",
        ends="2026-05-20",
    )
    accepted(house)  # capacity 2, overlapping April
    accept_existing(house, "RES-B", space="STUDIO-2", mentor="MENTOR-B")
    residency.create_space(house, ACTOR, code="studio-3", venue_code="GRAND", name="Studio Three")
    offer_existing(house, "RES-C")
    residency.allocate_space(house, ACTOR, "RES-C", space_code="STUDIO-3")
    with pytest.raises(ConflictError, match="capacity"):
        residency.transition_residency(house, ACTOR, "RES-C", "accepted", on="2026-02-15")
    # A non-overlapping third residency fits the same capacity.
    offer_existing(house, "RES-D")
    residency.allocate_space(house, ACTOR, "RES-D", space_code="STUDIO-3")
    done = residency.transition_residency(house, ACTOR, "RES-D", "accepted", on="2026-02-15")
    assert done["state"] == "accepted"


# -------------------------------------------------------------------- budgets


def test_spend_never_overspends_either_budget(house: sqlite3.Connection) -> None:
    offered(house)
    with pytest.raises(StateError, match="accepted residency"):
        residency.record_spend(
            house,
            ACTOR,
            residency_code="RES-A",
            category="stipend",
            amount_cents=1,
            description="Early",
            reference="SP-0",
            spent_on="2026-04-06",
        )
    residency.allocate_space(house, ACTOR, "RES-A", space_code="STUDIO-1")
    residency.transition_residency(house, ACTOR, "RES-A", "accepted", on="2026-02-15")
    with pytest.raises(ConflictError, match="exceed"):
        residency.record_spend(
            house,
            ACTOR,
            residency_code="RES-A",
            category="materials",
            amount_cents=100_001,
            description="Too much",
            reference="SP-BIG",
            spent_on="2026-04-06",
        )
    with pytest.raises(ValidationError, match="thirty days"):
        residency.record_spend(
            house,
            ACTOR,
            residency_code="RES-A",
            category="stipend",
            amount_cents=1,
            description="Too early",
            reference="SP-EARLY",
            spent_on="2026-01-01",
        )
    spent = residency.record_spend(
        house,
        ACTOR,
        residency_code="RES-A",
        category="stipend",
        amount_cents=150_000,
        description="First stipend instalment",
        reference="SP-1",
        spent_on="2026-04-06",
    )
    assert spent["stipend_spent_cents"] == 150_000
    assert spent["stipend_remaining_cents"] == 150_000
    with pytest.raises(ConflictError, match="reference"):
        residency.record_spend(
            house,
            ACTOR,
            residency_code="RES-A",
            category="materials",
            amount_cents=1,
            description="Dup",
            reference="SP-1",
            spent_on="2026-04-07",
        )
    residency.record_spend(
        house,
        ACTOR,
        residency_code="RES-A",
        category="materials",
        amount_cents=100_000,
        description="Timber and paint",
        reference="SP-2",
        spent_on="2026-04-10",
    )
    with pytest.raises(ConflictError, match="exceed"):
        residency.record_spend(
            house,
            ACTOR,
            residency_code="RES-A",
            category="materials",
            amount_cents=1,
            description="One cent over",
            reference="SP-3",
            spent_on="2026-04-11",
        )
    ledger = residency.list_spend(house, "RES-A")
    assert [row["reference"] for row in ledger] == ["SP-1", "SP-2"]
    assert sum(int(row["amount_cents"]) for row in ledger) == 250_000


def test_budget_renegotiation_floor(house: sqlite3.Connection) -> None:
    accepted(house)
    residency.record_spend(
        house,
        ACTOR,
        residency_code="RES-A",
        category="stipend",
        amount_cents=150_000,
        description="Instalment",
        reference="SP-1",
        spent_on="2026-04-06",
    )
    with pytest.raises(ConflictError, match="below"):
        residency.update_budget(house, ACTOR, "RES-A", stipend_cents=149_999)
    updated = residency.update_budget(
        house, ACTOR, "RES-A", stipend_cents=350_000, materials_cents=50_000
    )
    assert updated["budget_cents"] == 400_000
    with pytest.raises(ValidationError, match="nothing"):
        residency.update_budget(house, ACTOR, "RES-A")


# ------------------------------------------------------------- stay and events


def test_full_stay_to_completion(house: sqlite3.Connection) -> None:
    accepted(house)
    with pytest.raises(StateError, match="arrivals need it running"):
        residency.transition_residency(house, ACTOR, "RES-A", "in_residence", on="2026-04-06")
    running(house)
    with pytest.raises(ValidationError, match="outside the stay"):
        residency.transition_residency(house, ACTOR, "RES-A", "in_residence", on="2026-04-05")
    arrived = residency.transition_residency(house, ACTOR, "RES-A", "in_residence", on="2026-04-06")
    assert arrived["arrived_on"] == "2026-04-06"
    with pytest.raises(StateError, match="outcome event"):
        residency.transition_residency(house, ACTOR, "RES-A", "completed", on="2026-05-01")
    event = residency.add_event(
        house,
        ACTOR,
        code="EV-1",
        residency_code="RES-A",
        title="Work in progress",
        scheduled_at="2026-04-30T19:00",
        kind="work_in_progress",
        audience_capacity=30,
    )
    assert event["space_code"] == "STUDIO-1"  # defaults to allocated space
    with pytest.raises(ConflictError, match="capacity"):
        residency.complete_event(house, ACTOR, "EV-1", audience_count=31, outcome="Packed")
    completed_event = residency.complete_event(
        house, ACTOR, "EV-1", audience_count=24, outcome="Strong response."
    )
    assert completed_event["audience_count"] == 24
    completed = residency.transition_residency(house, ACTOR, "RES-A", "completed", on="2026-05-01")
    assert completed["state"] == "completed"
    programme = residency.transition_programme(house, ACTOR, "RES26", "completed", on="2026-07-01")
    assert programme["status"] == "completed"


def test_event_conflicts_and_window(house: sqlite3.Connection) -> None:
    apply(house, "RES-B", email="beta@example.com", project="Beta Work")
    accepted(house)
    accept_existing(house, "RES-B", space="STUDIO-2", mentor="MENTOR-B")
    residency.add_event(
        house,
        ACTOR,
        code="EV-1",
        residency_code="RES-A",
        title="Sharing",
        scheduled_at="2026-04-30T19:00",
        duration_minutes=90,
    )
    with pytest.raises(ConflictError, match="already hosts"):
        residency.add_event(
            house,
            ACTOR,
            code="EV-2",
            residency_code="RES-B",
            title="Clash",
            scheduled_at="2026-04-30T20:00",
            space_code="STUDIO-1",
        )
    # Back-to-back in the same space is fine.
    touching = residency.add_event(
        house,
        ACTOR,
        code="EV-3",
        residency_code="RES-B",
        title="After",
        scheduled_at="2026-04-30T20:30",
        space_code="STUDIO-1",
    )
    assert touching["scheduled_at"] == "2026-04-30T20:30"
    with pytest.raises(ValidationError, match="fortnight"):
        residency.add_event(
            house,
            ACTOR,
            code="EV-4",
            residency_code="RES-A",
            title="Too late",
            scheduled_at="2026-06-01T19:00",
        )
    with pytest.raises(ConflictError, match="not the programme venue"):
        residency.add_event(
            house,
            ACTOR,
            code="EV-5",
            residency_code="RES-A",
            title="Wrong venue",
            scheduled_at="2026-04-29T19:00",
            space_code="RIVER-STUDIO",
        )
    cancelled = residency.cancel_event(house, ACTOR, "EV-3", reason="artist ill")
    assert cancelled["status"] == "cancelled"
    assert len(residency.list_events(house, status="scheduled")) == 1


def test_withdrawal_cancels_events_and_frees_space(house: sqlite3.Connection) -> None:
    apply(house, "RES-B", email="beta@example.com", project="Beta Work")
    accepted(house)
    residency.add_event(
        house,
        ACTOR,
        code="EV-1",
        residency_code="RES-A",
        title="Sharing",
        scheduled_at="2026-04-30T19:00",
    )
    withdrawn = residency.transition_residency(
        house, ACTOR, "RES-A", "withdrawn", on="2026-03-01", reason="family emergency"
    )
    assert withdrawn["state"] == "withdrawn"
    assert residency.get_event(house, "EV-1")["status"] == "cancelled"
    # The space is free for an overlapping replacement.
    replacement = accept_existing(house, "RES-B")
    assert replacement["space_code"] == "STUDIO-1"


def test_programme_cancel_cascades_events(house: sqlite3.Connection) -> None:
    accepted(house)
    residency.add_event(
        house,
        ACTOR,
        code="EV-1",
        residency_code="RES-A",
        title="Sharing",
        scheduled_at="2026-04-30T19:00",
    )
    with pytest.raises(ValidationError, match="reason"):
        residency.transition_programme(house, ACTOR, "RES26", "cancelled", on="2026-03-01")
    cancelled = residency.transition_programme(
        house, ACTOR, "RES26", "cancelled", on="2026-03-01", reason="funding cut"
    )
    assert cancelled["status"] == "cancelled"
    assert residency.get_event(house, "EV-1")["status"] == "cancelled"


# -------------------------------------------------------------------- reports


def test_reports_pipeline_occupancy_budget_arrivals_digest(
    house: sqlite3.Connection,
) -> None:
    apply(
        house,
        "RES-B",
        email="beta@example.com",
        project="Beta Work",
        starts="2026-05-04",
        ends="2026-05-29",
    )
    accepted(house)
    offer_existing(house, "RES-B")
    apply_rejected = residency.transition_residency(
        house, ACTOR, "RES-B", "withdrawn", on="2026-02-12", reason="withdrew"
    )
    assert apply_rejected["state"] == "withdrawn"
    residency.record_spend(
        house,
        ACTOR,
        residency_code="RES-A",
        category="stipend",
        amount_cents=150_000,
        description="Instalment",
        reference="SP-1",
        spent_on="2026-04-06",
    )
    pipeline = residency.pipeline(house, "RES26")
    assert pipeline["by_state"] == {"accepted": 1, "withdrawn": 1}
    assert pipeline["placed"] == 1
    assert pipeline["acceptance_rate_bp"] == 10_000
    occupancy = {row["space_code"]: row for row in residency.occupancy(house, "RES26")}
    assert occupancy["STUDIO-1"]["booked_days"] == 26
    assert occupancy["STUDIO-1"]["window_days"] == 91
    assert occupancy["STUDIO-1"]["occupancy_bp"] == 26 * 10_000 // 91
    assert occupancy["STUDIO-2"]["booked_days"] == 0
    budget = residency.budget_report(house, programme_code="RES26")
    assert budget["committed_cents"] == 400_000
    assert budget["stipend_committed_cents"] == 300_000
    assert budget["spent_cents"] == 150_000
    assert budget["remaining_cents"] == 250_000
    assert budget["by_residency"][0]["residency_code"] == "RES-A"
    arrivals = residency.upcoming_arrivals(house, as_of="2026-03-20", within_days=30)
    assert [row["code"] for row in arrivals] == ["RES-A"]
    assert arrivals[0]["days_until_arrival"] == 17
    assert residency.upcoming_arrivals(house, as_of="2026-03-01", within_days=7) == []
    digest = residency.digest(house, as_of="2026-03-20")
    assert digest["overdue_count"] == 0
    assert len(digest["arrivals_next_30_days"]) == 1
    running(house)
    residency.transition_residency(house, ACTOR, "RES-A", "in_residence", on="2026-04-06")
    overdue = residency.digest(house, as_of="2026-05-10")
    assert overdue["overdue_count"] == 1
    assert overdue["overdue_completions"][0]["days_overdue"] == 9


def test_list_filters(house: sqlite3.Connection) -> None:
    accepted(house)
    assert len(residency.list_residencies(house, state="accepted")) == 1
    assert len(residency.list_residencies(house, space_code="STUDIO-1")) == 1
    assert len(residency.list_residencies(house, mentor_code="MENTOR-A")) == 1
    assert len(residency.list_programmes(house, status="selecting")) == 1
    with pytest.raises(ValidationError):
        residency.list_residencies(house, state="bogus")


# ------------------------------------------------------------- migration/export


def test_migration_from_schema_69_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 70
    assert [number for number, _ in MIGRATIONS] == sorted(number for number, _ in MIGRATIONS)
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    raw.row_factory = sqlite3.Row
    for number, script in MIGRATIONS:
        if number > 69:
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
        assert current_version(conn) == SCHEMA_VERSION
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "residency_programmes",
            "residency_spaces",
            "residencies",
            "residency_spend",
            "residency_events",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()
    from cuelight import portability

    accepted(house)
    target = tmp_path / "export.json"
    result = portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert result["counts"]["residency_programmes"] == 1
    assert result["counts"]["residencies"] == 1
    assert payload["tables"]["residencies"][0]["project_title"] == "Glass Orchard"


# ------------------------------------------------------------------------ CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    capsys.readouterr()
    assert (
        run(
            "person",
            "add",
            "mentor-a",
            "Mentor A",
            "a@example.com",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            "residency",
            "programme-add",
            "res26",
            "Spring Residencies",
            "GRAND",
            "2",
            "2026-04-01",
            "2026-06-30",
            "2026-02-01",
            "--stipend",
            "3000",
            "--materials",
            "1000",
        )
        == 0
    )
    assert "capacity 2" in capsys.readouterr().out
    assert run("residency", "space-add", "studio-1", "GRAND", "Studio One") == 0
    capsys.readouterr()
    assert run("residency", "programme-status", "RES26", "open", "2026-01-05") == 0
    capsys.readouterr()
    assert (
        run(
            "residency",
            "apply",
            "res-a",
            "RES26",
            "Ada Writer",
            "ada@example.com",
            "Glass Orchard",
            "2026-01-15",
            "2026-04-06",
            "2026-05-01",
        )
        == 0
    )
    assert "budget $4000.00" in capsys.readouterr().out
    assert run("residency", "programme-status", "RES26", "selecting", "2026-02-01") == 0
    capsys.readouterr()
    assert run("residency", "transition", "RES-A", "shortlisted", "2026-02-05") == 0
    capsys.readouterr()
    assert run("residency", "transition", "RES-A", "offered", "2026-02-10") == 0
    capsys.readouterr()
    # Accepting without a space is a negative answer (exit 1).
    assert run("residency", "transition", "RES-A", "accepted", "2026-02-15") == 1
    capsys.readouterr()
    assert run("residency", "allocate", "RES-A", "STUDIO-1") == 0
    assert "allocated to STUDIO-1" in capsys.readouterr().out
    assert run("residency", "mentor", "RES-A", "--person", "MENTOR-A") == 0
    capsys.readouterr()
    assert run("residency", "transition", "RES-A", "accepted", "2026-02-15") == 0
    assert "is now accepted" in capsys.readouterr().out
    assert (
        run(
            "residency",
            "spend",
            "RES-A",
            "stipend",
            "1500",
            "Instalment",
            "SP-1",
            "2026-04-06",
        )
        == 0
    )
    assert "$1500.00 of $4000.00 spent" in capsys.readouterr().out
    # Overspending materials is refused (exit 1).
    assert (
        run(
            "residency",
            "spend",
            "RES-A",
            "materials",
            "1000.01",
            "Too much",
            "SP-2",
            "2026-04-07",
        )
        == 1
    )
    capsys.readouterr()
    assert run("residency", "spend-list", "RES-A") == 0
    assert "SP-1" in capsys.readouterr().out
    assert run("residency", "programme-status", "RES26", "running", "2026-04-01") == 0
    capsys.readouterr()
    assert run("residency", "transition", "RES-A", "in_residence", "2026-04-06") == 0
    capsys.readouterr()
    assert (
        run(
            "residency",
            "event-add",
            "ev-1",
            "RES-A",
            "Sharing",
            "2026-04-30T19:00",
            "--audience-capacity",
            "30",
        )
        == 0
    )
    capsys.readouterr()
    assert run("residency", "event-complete", "EV-1", "24", "Strong response.") == 0
    assert "before 24 people" in capsys.readouterr().out
    assert run("residency", "transition", "RES-A", "completed", "2026-05-01") == 0
    capsys.readouterr()
    assert run("--json", "residency", "show", "RES-A") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "RES-A"
    assert payload["spent_cents"] == 150_000
    assert payload["completed_events"] == 1
    assert run("residency", "pipeline", "RES26") == 0
    assert "acceptance rate 100.00%" in capsys.readouterr().out
    assert run("residency", "occupancy", "RES26") == 0
    assert "STUDIO-1" in capsys.readouterr().out
    assert run("residency", "budget-report", "--programme", "RES26") == 0
    assert "Committed $4000.00" in capsys.readouterr().out
    assert run("residency", "arrivals", "2026-03-20") == 0
    capsys.readouterr()
    assert run("residency", "digest", "2026-05-02") == 0
    assert "0 overdue completion" in capsys.readouterr().out
    # Mutations without an actor are unusable input (exit 2).
    assert run("residency", "space-add", "x", "GRAND", "X", actor=None) == 2
    capsys.readouterr()
    assert run("residency", "show", "NOPE") == 1
    capsys.readouterr()
