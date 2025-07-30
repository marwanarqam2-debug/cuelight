"""Contractors and permit-to-work: compliance, permits, attendance."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import date

import pytest

from cuelight import contractors, portability
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

COVERAGE = {
    "public_liability_insurance": 200_000_000,
    "employers_liability": 100_000_000,
}


def company(conn: sqlite3.Connection, code: str = "acme", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "name": f"{code.title()} Ltd",
        "trade": "electrical",
        "contact_name": "Jo Bloggs",
        "contact_email": f"jo@{code}.example",
    }
    values.update(overrides)
    return contractors.add_company(conn, ACTOR, **values)  # type: ignore[arg-type]


def document(
    conn: sqlite3.Connection,
    code: str,
    kind: str,
    company_code: str = "ACME",
    **overrides: object,
) -> dict:
    values: dict[str, object] = {
        "code": code,
        "company_code": company_code,
        "kind": kind,
        "reference": f"REF-{code.upper()}",
        "valid_from_on": "2026-01-01",
        "valid_to_on": "2026-12-31",
        "coverage_cents": COVERAGE.get(kind, 0),
    }
    values.update(overrides)
    return contractors.add_document(conn, ACTOR, **values)  # type: ignore[arg-type]


def compliant(conn: sqlite3.Connection, company_code: str = "ACME", prefix: str = "d") -> None:
    for index, kind in enumerate(contractors.DOCUMENT_KINDS, start=1):
        document(conn, f"{prefix}{index}", kind, company_code)


def worker(conn: sqlite3.Connection, code: str = "w1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "company_code": "ACME",
        "name": f"Worker {code.upper()}",
        "role": "electrician",
        "card_number": f"CSCS-{code.upper()}",
        "card_expires_on": "2027-06-01",
        "induction_on": "2026-08-01",
    }
    values.update(overrides)
    return contractors.add_worker(conn, ACTOR, **values)  # type: ignore[arg-type]


def stocked(conn: sqlite3.Connection) -> None:
    company(conn)
    compliant(conn)
    worker(conn, "w1")
    worker(conn, "w2")


def permit(conn: sqlite3.Connection, code: str = "p1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "company_code": "ACME",
        "area": "Stage left",
        "kind": "electrical",
        "description": "Rewire dimmers",
        "starts_at": "2026-09-07T09:00",
        "ends_at": "2026-09-07T17:00",
        "isolations": "DB2 locked off and tagged",
        "precautions": "Barriers and signage",
    }
    values.update(overrides)
    return contractors.add_permit(conn, ACTOR, **values)  # type: ignore[arg-type]


def issued(conn: sqlite3.Connection, code: str = "p1", **overrides: object) -> dict:
    made = permit(conn, code, **overrides)
    contractors.add_permit_worker(conn, ACTOR, str(made["code"]), "W1")
    return contractors.issue_permit(conn, ACTOR, str(made["code"]), at="2026-09-07T08:30")


# ------------------------------------------------------------------- helpers


def test_pure_helpers() -> None:
    assert contractors.add_months(date(2026, 8, 1), 12) == date(2027, 8, 1)
    assert contractors.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert contractors.add_months(date(2024, 2, 29), 12) == date(2025, 2, 28)
    assert contractors.add_months(date(2026, 12, 15), 2) == date(2027, 2, 15)
    assert contractors.kinds_incompatible("hot_works", "confined_space")
    assert contractors.kinds_incompatible("confined_space", "hot_works")
    assert contractors.kinds_incompatible("working_at_height", "general")
    assert contractors.kinds_incompatible("electrical", "electrical")
    assert not contractors.kinds_incompatible("general", "general")
    assert not contractors.kinds_incompatible("general", "electrical")
    assert not contractors.kinds_incompatible("general", "confined_space")
    assert "licence" in contractors.required_document_kinds("electrical")
    assert "licence" not in contractors.required_document_kinds("general")
    assert "licence" not in contractors.required_document_kinds("hot_works")


# ----------------------------------------------------------------- companies


def test_company_registration_and_views(conn: sqlite3.Connection) -> None:
    made = company(conn, notes="Gate code held by stage door")
    assert made["code"] == "ACME"
    assert made["status"] == "approved"
    assert made["workers"] == 0
    assert made["current_documents"] == 0
    assert [row["code"] for row in contractors.list_companies(conn)] == ["ACME"]
    assert contractors.list_companies(conn, status="suspended") == []
    assert contractors.list_companies(conn, trade="electrical")[0]["code"] == "ACME"
    with pytest.raises(NotFoundError):
        contractors.get_company(conn, "NOPE")
    with pytest.raises(ValidationError):
        contractors.list_companies(conn, status="bogus")
    with pytest.raises(ValidationError):
        company(conn, "bad", trade="plumbing")
    with pytest.raises(ValidationError):
        company(conn, "bad2", contact_email="not-an-email")
    with pytest.raises(ConflictError):
        company(conn)
    with pytest.raises(ConflictError):
        company(conn, "acme2", name="acme ltd")


def test_company_transitions(conn: sqlite3.Connection) -> None:
    company(conn)
    suspended = contractors.set_company_status(conn, ACTOR, "ACME", "suspended")
    assert suspended["status"] == "suspended"
    with pytest.raises(StateError):
        contractors.set_company_status(conn, ACTOR, "ACME", "suspended")
    reinstated = contractors.set_company_status(conn, ACTOR, "ACME", "approved")
    assert reinstated["status"] == "approved"
    removed = contractors.set_company_status(conn, ACTOR, "ACME", "removed")
    assert removed["status"] == "removed"
    with pytest.raises(StateError):
        contractors.set_company_status(conn, ACTOR, "ACME", "approved")
    # The name is free again once the old record is removed.
    company(conn, "acme2", name="Acme Ltd")


def test_removal_refused_with_live_permit(conn: sqlite3.Connection) -> None:
    stocked(conn)
    issued(conn)
    with pytest.raises(StateError) as caught:
        contractors.set_company_status(conn, ACTOR, "ACME", "removed")
    assert caught.value.code == "contractor_has_live_permits"
    # Suspension is allowed and flags the live permit in the digest.
    contractors.set_company_status(conn, ACTOR, "ACME", "suspended")
    digest = contractors.digest(conn, at="2026-09-07T08:45")
    assert digest["suspended_live_permits"] == 1
    assert digest["attention_count"] >= 1
    # Nobody may sign in while the company is suspended.
    with pytest.raises(StateError) as caught:
        contractors.sign_in(conn, ACTOR, "P1", "W1", at="2026-09-07T09:05")
    assert caught.value.code == "contractor_not_approved"
    contractors.set_company_status(conn, ACTOR, "ACME", "approved")
    contractors.sign_in(conn, ACTOR, "P1", "W1", at="2026-09-07T09:05")


# ----------------------------------------------------------------- documents


def test_document_registration_and_supersession(conn: sqlite3.Connection) -> None:
    company(conn)
    made = document(conn, "d1", "public_liability_insurance")
    assert made["superseded_code"] is None
    assert made["meets_minimum_cover"] is True
    assert made["minimum_cover_cents"] == 100_000_000
    renewed = document(
        conn,
        "d9",
        "public_liability_insurance",
        valid_from_on="2027-01-01",
        valid_to_on="2027-12-31",
    )
    assert renewed["superseded_code"] == "D1"
    assert contractors.get_document(conn, "D1")["status"] == "superseded"
    current = contractors.list_documents(conn, company_code="ACME", status="current")
    assert [row["code"] for row in current] == ["D9"]
    assert len(contractors.list_documents(conn, kind="public_liability_insurance")) == 2
    assert contractors.get_company(conn, "ACME")["current_documents"] == 1
    with pytest.raises(NotFoundError):
        contractors.get_document(conn, "NOPE")
    with pytest.raises(ConflictError):
        document(conn, "d9", "risk_assessment")


def test_document_refusals(conn: sqlite3.Connection) -> None:
    company(conn)
    with pytest.raises(ValidationError) as caught:
        document(conn, "d1", "public_liability_insurance", coverage_cents=0)
    assert caught.value.code == "coverage_required"
    with pytest.raises(ValidationError) as caught:
        document(conn, "d1", "risk_assessment", coverage_cents=500)
    assert caught.value.code == "coverage_not_applicable"
    with pytest.raises(ValidationError):
        document(
            conn,
            "d1",
            "risk_assessment",
            valid_from_on="2026-12-31",
            valid_to_on="2026-01-01",
        )
    with pytest.raises(ValidationError):
        contractors.add_document(
            conn,
            ACTOR,
            code="d1",
            company_code="ACME",
            kind="bogus",
            reference="R",
            valid_from_on="2026-01-01",
            valid_to_on="2026-12-31",
        )
    low = document(conn, "d2", "public_liability_insurance", coverage_cents=50_000_000)
    assert low["meets_minimum_cover"] is False
    contractors.set_company_status(conn, ACTOR, "ACME", "removed")
    with pytest.raises(StateError):
        document(conn, "d3", "risk_assessment")


# ------------------------------------------------------------------- workers


def test_worker_registration_and_induction(conn: sqlite3.Connection) -> None:
    company(conn)
    made = worker(conn)
    assert made["induction_expires_on"] == "2027-08-01"
    assert made["inducted"] is True
    assert made["permits"] == 0
    bare = worker(conn, "w2", card_number="", card_expires_on=None, induction_on=None)
    assert bare["inducted"] is False
    assert bare["induction_expires_on"] is None
    renewed = contractors.record_induction(conn, ACTOR, "W2", induction_on="2026-09-01")
    assert renewed["induction_expires_on"] == "2027-09-01"
    short = contractors.record_induction(
        conn, ACTOR, "W2", induction_on="2026-09-01", induction_months=6
    )
    assert short["induction_expires_on"] == "2027-03-01"
    carded = contractors.set_worker_card(
        conn, ACTOR, "W2", card_number="CSCS-NEW", card_expires_on="2028-01-01"
    )
    assert carded["card_number"] == "CSCS-NEW"
    assert [row["code"] for row in contractors.list_workers(conn, company_code="ACME")] == [
        "W1",
        "W2",
    ]
    with pytest.raises(NotFoundError):
        contractors.get_worker(conn, "NOPE")


def test_worker_refusals(conn: sqlite3.Connection) -> None:
    company(conn)
    worker(conn)
    with pytest.raises(ConflictError):
        worker(conn)
    with pytest.raises(ConflictError) as caught:
        worker(conn, "w2", card_number="CSCS-W1")
    assert caught.value.code == "contractor_card_exists"
    with pytest.raises(ValidationError) as caught:
        worker(conn, "w2", card_expires_on=None)
    assert caught.value.code == "bad_card"
    with pytest.raises(ValidationError):
        worker(conn, "w2", card_number="", card_expires_on="2027-01-01")
    with pytest.raises(ValidationError):
        contractors.record_induction(
            conn, ACTOR, "W1", induction_on="2026-09-01", induction_months=99
        )
    contractors.set_worker_status(conn, ACTOR, "W1", "left")
    with pytest.raises(StateError):
        contractors.record_induction(conn, ACTOR, "W1", induction_on="2026-09-01")
    with pytest.raises(StateError):
        contractors.set_worker_card(
            conn, ACTOR, "W1", card_number="X", card_expires_on="2027-01-01"
        )
    with pytest.raises(StateError):
        contractors.set_worker_status(conn, ACTOR, "W1", "active")
    # The card number is free once its holder has left.
    worker(conn, "w3", card_number="CSCS-W1")


def test_worker_status_blocked_on_site(conn: sqlite3.Connection) -> None:
    stocked(conn)
    issued(conn)
    contractors.sign_in(conn, ACTOR, "P1", "W1", at="2026-09-07T09:05")
    with pytest.raises(StateError) as caught:
        contractors.set_worker_status(conn, ACTOR, "W1", "suspended")
    assert caught.value.code == "contractor_worker_on_site"
    contractors.sign_out(conn, ACTOR, "P1", "W1", at="2026-09-07T12:00")
    contractors.set_worker_status(conn, ACTOR, "W1", "suspended")
    assert contractors.get_worker(conn, "W1")["status"] == "suspended"


# ------------------------------------------------------------------- permits


def test_permit_drafting_rules(conn: sqlite3.Connection) -> None:
    stocked(conn)
    made = permit(conn)
    assert made["status"] == "draft"
    assert made["minutes"] == 480
    assert made["workers"] == []
    with pytest.raises(ConflictError):
        permit(conn)
    with pytest.raises(ValidationError):
        permit(conn, "p2", ends_at="2026-09-07T09:00")
    with pytest.raises(ValidationError):
        permit(conn, "p2", ends_at="2026-09-20T17:00")
    with pytest.raises(ValidationError) as caught:
        permit(conn, "p2", kind="hot_works", fire_watch_minutes=0)
    assert caught.value.code == "fire_watch_required"
    with pytest.raises(ValidationError) as caught:
        permit(conn, "p2", fire_watch_minutes=60)
    assert caught.value.code == "fire_watch_not_applicable"
    with pytest.raises(ValidationError) as caught:
        permit(conn, "p2", isolations="")
    assert caught.value.code == "isolations_required"
    with pytest.raises(ValidationError) as caught:
        permit(conn, "p2", kind="working_at_height", precautions="")
    assert caught.value.code == "precautions_required"
    general = permit(
        conn,
        "p3",
        kind="general",
        isolations="",
        precautions="",
        description="Paint the foyer",
    )
    assert general["kind"] == "general"
    contractors.set_company_status(conn, ACTOR, "ACME", "suspended")
    with pytest.raises(StateError) as caught:
        permit(conn, "p4")
    assert caught.value.code == "contractor_not_approved"
    with pytest.raises(NotFoundError):
        contractors.get_permit(conn, "NOPE")
    assert [row["code"] for row in contractors.list_permits(conn, area="stage LEFT")] == [
        "P1",
        "P3",
    ]


def test_naming_workers(conn: sqlite3.Connection) -> None:
    stocked(conn)
    company(conn, "beta", name="Beta Builders", trade="building")
    worker(conn, "w9", company_code="BETA", card_number="CSCS-W9")
    permit(conn)
    named = contractors.add_permit_worker(conn, ACTOR, "P1", "W1")
    assert named["worker_codes"] == ["W1"]
    with pytest.raises(ConflictError):
        contractors.add_permit_worker(conn, ACTOR, "P1", "W1")
    with pytest.raises(ConflictError) as caught:
        contractors.add_permit_worker(conn, ACTOR, "P1", "W9")
    assert caught.value.code == "contractor_worker_company_mismatch"
    struck = contractors.remove_permit_worker(conn, ACTOR, "P1", "W1")
    assert struck["workers"] == []
    with pytest.raises(NotFoundError):
        contractors.remove_permit_worker(conn, ACTOR, "P1", "W1")
    contractors.add_permit_worker(conn, ACTOR, "P1", "W2")
    contractors.issue_permit(conn, ACTOR, "P1", at="2026-09-07T08:30")
    with pytest.raises(StateError):
        contractors.add_permit_worker(conn, ACTOR, "P1", "W1")
    with pytest.raises(StateError):
        contractors.remove_permit_worker(conn, ACTOR, "P1", "W2")


def test_naming_eligibility_refusals(conn: sqlite3.Connection) -> None:
    company(conn)
    compliant(conn)
    permit(conn)
    worker(conn, "w1", induction_on=None)
    with pytest.raises(StateError) as caught:
        contractors.add_permit_worker(conn, ACTOR, "P1", "W1")
    assert caught.value.code == "contractor_worker_not_inducted"
    worker(conn, "w2", induction_on="2025-08-01")  # expired 2022-08-01
    with pytest.raises(StateError) as caught:
        contractors.add_permit_worker(conn, ACTOR, "P1", "W2")
    assert caught.value.code == "contractor_induction_expired"
    worker(conn, "w3", card_number="", card_expires_on=None)
    with pytest.raises(StateError) as caught:
        contractors.add_permit_worker(conn, ACTOR, "P1", "W3")
    assert caught.value.code == "contractor_card_required"
    worker(conn, "w4", card_expires_on="2026-09-01")
    with pytest.raises(StateError) as caught:
        contractors.add_permit_worker(conn, ACTOR, "P1", "W4")
    assert caught.value.code == "contractor_card_expired"
    worker(conn, "w5")
    contractors.set_worker_status(conn, ACTOR, "W5", "suspended")
    with pytest.raises(StateError) as caught:
        contractors.add_permit_worker(conn, ACTOR, "P1", "W5")
    assert caught.value.code == "contractor_worker_not_active"
    worker(conn, "w6")
    contractors.set_company_status(conn, ACTOR, "ACME", "suspended")
    with pytest.raises(StateError) as caught:
        contractors.add_permit_worker(conn, ACTOR, "P1", "W6")
    assert caught.value.code == "contractor_not_approved"


def test_issue_happy_path_and_refusals(conn: sqlite3.Connection) -> None:
    stocked(conn)
    permit(conn)
    with pytest.raises(StateError) as caught:
        contractors.issue_permit(conn, ACTOR, "P1", at="2026-09-07T08:30")
    assert caught.value.code == "contractor_permit_no_workers"
    contractors.add_permit_worker(conn, ACTOR, "P1", "W1")
    with pytest.raises(ValidationError):
        contractors.issue_permit(conn, ACTOR, "P1", at="2026-09-07T17:00")
    made = contractors.issue_permit(conn, ACTOR, "P1", at="2026-09-07T08:30")
    assert made["status"] == "issued"
    assert made["issued_by"] == ACTOR
    with pytest.raises(StateError):
        contractors.issue_permit(conn, ACTOR, "P1", at="2026-09-07T08:45")


def test_issue_document_gates(conn: sqlite3.Connection) -> None:
    company(conn)
    worker(conn)
    permit(conn)
    contractors.add_permit_worker(conn, ACTOR, "P1", "W1")
    with pytest.raises(StateError) as caught:
        contractors.issue_permit(conn, ACTOR, "P1", at="2026-09-07T08:30")
    assert caught.value.code == "contractor_document_missing"
    compliant(conn)
    # Electrical work needs the licence document, which compliant()
    # supplied; supersede it with one that lapses mid-window.
    document(conn, "d9", "licence", valid_to_on="2026-09-07")
    # Covering the end date itself is fine...
    contractors.issue_permit(conn, ACTOR, "P1", at="2026-09-07T08:30")
    permit(
        conn,
        "p2",
        starts_at="2026-09-08T09:00",
        ends_at="2026-09-08T17:00",
        area="Stage right",
    )
    worker(conn, "w2")
    contractors.add_permit_worker(conn, ACTOR, "P2", "W2")
    with pytest.raises(StateError) as caught:
        contractors.issue_permit(conn, ACTOR, "P2", at="2026-09-08T08:30")
    assert caught.value.code == "contractor_document_not_covering"
    document(conn, "d10", "licence")
    document(conn, "d11", "public_liability_insurance", coverage_cents=50_000_000)
    with pytest.raises(StateError) as caught:
        contractors.issue_permit(conn, ACTOR, "P2", at="2026-09-08T08:30")
    assert caught.value.code == "contractor_underinsured"
    document(conn, "d12", "public_liability_insurance")
    contractors.issue_permit(conn, ACTOR, "P2", at="2026-09-08T08:30")


def test_issue_rechecks_worker_and_company(conn: sqlite3.Connection) -> None:
    stocked(conn)
    permit(conn)
    contractors.add_permit_worker(conn, ACTOR, "P1", "W1")
    contractors.set_worker_status(conn, ACTOR, "W1", "suspended")
    with pytest.raises(StateError) as caught:
        contractors.issue_permit(conn, ACTOR, "P1", at="2026-09-07T08:30")
    assert caught.value.code == "contractor_worker_not_active"
    contractors.set_worker_status(conn, ACTOR, "W1", "active")
    contractors.set_company_status(conn, ACTOR, "ACME", "suspended")
    with pytest.raises(StateError) as caught:
        contractors.issue_permit(conn, ACTOR, "P1", at="2026-09-07T08:30")
    assert caught.value.code == "contractor_not_approved"


def test_area_conflict_matrix(conn: sqlite3.Connection) -> None:
    stocked(conn)
    worker(conn, "w3")
    worker(conn, "w4")
    issued(conn, "p1")  # electrical, Stage left, W1
    # Same kind, same area, overlapping: refused.
    permit(conn, "p2")
    contractors.add_permit_worker(conn, ACTOR, "P2", "W2")
    with pytest.raises(ConflictError) as caught:
        contractors.issue_permit(conn, ACTOR, "P2", at="2026-09-07T08:30")
    assert caught.value.code == "contractor_permit_area_conflict"
    # Incompatible pair (electrical vs hot works is compatible in the
    # matrix; electrical vs confined space is not).
    permit(
        conn,
        "p3",
        kind="confined_space",
        description="Inspect the pit",
        isolations="Ventilation running",
        precautions="Rescue kit at hatch",
    )
    contractors.add_permit_worker(conn, ACTOR, "P3", "W3")
    with pytest.raises(ConflictError) as caught:
        contractors.issue_permit(conn, ACTOR, "P3", at="2026-09-07T08:30")
    assert caught.value.code == "contractor_permit_area_conflict"
    # Same work in a different area is fine.
    permit(conn, "p4", area="Stage right")
    contractors.add_permit_worker(conn, ACTOR, "P4", "W4")
    contractors.issue_permit(conn, ACTOR, "P4", at="2026-09-07T08:30")
    # Back-to-back in the same area is not overlap.
    permit(conn, "p5", starts_at="2026-09-07T17:00", ends_at="2026-09-07T19:00")
    contractors.add_permit_worker(conn, ACTOR, "P5", "W2")
    contractors.issue_permit(conn, ACTOR, "P5", at="2026-09-07T08:30")
    # General permits may share an area with each other, but not with
    # work at height above them.
    permit(
        conn,
        "p6",
        kind="general",
        area="Foyer",
        isolations="",
        precautions="",
        description="Paint",
    )
    contractors.add_permit_worker(conn, ACTOR, "P6", "W1")
    with pytest.raises(ConflictError) as caught:
        contractors.issue_permit(conn, ACTOR, "P6", at="2026-09-07T08:30")
    assert caught.value.code == "contractor_worker_overlap"
    permit(
        conn,
        "p7",
        kind="general",
        area="Foyer",
        isolations="",
        precautions="",
        description="Clean",
        starts_at="2026-09-08T09:00",
        ends_at="2026-09-08T17:00",
    )
    contractors.add_permit_worker(conn, ACTOR, "P7", "W2")
    contractors.issue_permit(conn, ACTOR, "P7", at="2026-09-08T08:30")
    permit(
        conn,
        "p8",
        kind="general",
        area="Foyer",
        isolations="",
        precautions="",
        description="Polish",
        starts_at="2026-09-08T10:00",
        ends_at="2026-09-08T12:00",
    )
    contractors.add_permit_worker(conn, ACTOR, "P8", "W3")
    contractors.issue_permit(conn, ACTOR, "P8", at="2026-09-08T08:30")
    permit(
        conn,
        "p9",
        kind="working_at_height",
        area="Foyer",
        description="Change foyer lamps",
        isolations="",
        precautions="Tower scaffold, barriers below",
        starts_at="2026-09-08T10:00",
        ends_at="2026-09-08T12:00",
    )
    contractors.add_permit_worker(conn, ACTOR, "P9", "W4")
    with pytest.raises(ConflictError) as caught:
        contractors.issue_permit(conn, ACTOR, "P9", at="2026-09-08T08:30")
    assert caught.value.code == "contractor_permit_area_conflict"


def test_worker_overlap_across_areas(conn: sqlite3.Connection) -> None:
    stocked(conn)
    issued(conn, "p1")
    permit(conn, "p2", area="Stage right")
    contractors.add_permit_worker(conn, ACTOR, "P2", "W1")
    with pytest.raises(ConflictError) as caught:
        contractors.issue_permit(conn, ACTOR, "P2", at="2026-09-07T08:30")
    assert caught.value.code == "contractor_worker_overlap"
    # Cancelling the first permit frees the worker.
    contractors.cancel_permit(conn, ACTOR, "P1", reason="Postponed")
    contractors.issue_permit(conn, ACTOR, "P2", at="2026-09-07T08:30")


# ---------------------------------------------------------------- attendance


def test_sign_in_out_and_completion(conn: sqlite3.Connection) -> None:
    stocked(conn)
    made = issued(conn)
    assert made["status"] == "issued"
    with pytest.raises(ValidationError):
        contractors.sign_in(conn, ACTOR, "P1", "W1", at="2026-09-07T08:00")
    with pytest.raises(NotFoundError):
        contractors.sign_in(conn, ACTOR, "P1", "W2", at="2026-09-07T09:05")
    active = contractors.sign_in(conn, ACTOR, "P1", "W1", at="2026-09-07T08:45")
    assert active["status"] == "active"
    assert active["signed_in_count"] == 1
    with pytest.raises(StateError):
        contractors.sign_in(conn, ACTOR, "P1", "W1", at="2026-09-07T09:10")
    with pytest.raises(StateError) as caught:
        contractors.complete_permit(conn, ACTOR, "P1", at="2026-09-07T16:00")
    assert caught.value.code == "contractor_permit_workers_outstanding"
    with pytest.raises(ValidationError):
        contractors.sign_out(conn, ACTOR, "P1", "W1", at="2026-09-07T08:45")
    contractors.sign_out(conn, ACTOR, "P1", "W1", at="2026-09-07T16:00")
    with pytest.raises(StateError):
        contractors.sign_out(conn, ACTOR, "P1", "W1", at="2026-09-07T16:05")
    with pytest.raises(ValidationError):
        contractors.complete_permit(conn, ACTOR, "P1", at="2026-09-07T15:00")
    done = contractors.complete_permit(conn, ACTOR, "P1", at="2026-09-07T16:05")
    assert done["status"] == "completed"
    assert done["actual_ends_at"] == "2026-09-07T16:00"
    assert done["early_finish"] is True
    assert done["overrun_minutes"] == 0
    with pytest.raises(StateError):
        contractors.complete_permit(conn, ACTOR, "P1", at="2026-09-07T16:10")
    with pytest.raises(StateError):
        contractors.sign_in(conn, ACTOR, "P1", "W1", at="2026-09-07T16:10")


def test_no_show_and_all_no_show_completion(conn: sqlite3.Connection) -> None:
    stocked(conn)
    permit(conn)
    contractors.add_permit_worker(conn, ACTOR, "P1", "W1")
    contractors.add_permit_worker(conn, ACTOR, "P1", "W2")
    contractors.issue_permit(conn, ACTOR, "P1", at="2026-09-07T08:30")
    with pytest.raises(ValidationError):
        contractors.mark_no_show(conn, ACTOR, "P1", "W1", at="2026-09-07T08:45")
    contractors.mark_no_show(conn, ACTOR, "P1", "W1", at="2026-09-07T09:30")
    with pytest.raises(StateError):
        contractors.mark_no_show(conn, ACTOR, "P1", "W1", at="2026-09-07T09:35")
    with pytest.raises(StateError):
        contractors.sign_in(conn, ACTOR, "P1", "W1", at="2026-09-07T09:40")
    contractors.mark_no_show(conn, ACTOR, "P1", "W2", at="2026-09-07T09:45")
    done = contractors.complete_permit(conn, ACTOR, "P1", at="2026-09-07T10:00")
    assert done["status"] == "completed"
    assert done["no_show_count"] == 2
    assert done["actual_ends_at"] == "2026-09-07T10:00"


def test_hot_works_fire_watch(conn: sqlite3.Connection) -> None:
    stocked(conn)
    permit(
        conn,
        "p1",
        kind="hot_works",
        description="Weld the rostrum",
        isolations="",
        precautions="Extinguisher and blanket",
        fire_watch_minutes=60,
    )
    contractors.add_permit_worker(conn, ACTOR, "P1", "W1")
    contractors.issue_permit(conn, ACTOR, "P1", at="2026-09-07T08:30")
    contractors.sign_in(conn, ACTOR, "P1", "W1", at="2026-09-07T09:05")
    contractors.sign_out(conn, ACTOR, "P1", "W1", at="2026-09-07T15:00")
    with pytest.raises(StateError) as caught:
        contractors.complete_permit(conn, ACTOR, "P1", at="2026-09-07T15:30")
    assert caught.value.code == "fire_watch_not_elapsed"
    done = contractors.complete_permit(conn, ACTOR, "P1", at="2026-09-07T16:00")
    assert done["status"] == "completed"
    assert done["actual_ends_at"] == "2026-09-07T15:00"


def test_cancel_and_expire(conn: sqlite3.Connection) -> None:
    stocked(conn)
    permit(conn, "p1")
    cancelled = contractors.cancel_permit(conn, ACTOR, "P1", reason="No longer needed")
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancel_reason"] == "No longer needed"
    with pytest.raises(StateError):
        contractors.cancel_permit(conn, ACTOR, "P1")
    issued(conn, "p2", area="Stage right")
    with pytest.raises(ValidationError):
        contractors.expire_permit(conn, ACTOR, "P2", at="2026-09-07T16:00")
    expired = contractors.expire_permit(conn, ACTOR, "P2", at="2026-09-07T17:30")
    assert expired["status"] == "expired"
    issued(conn, "p3", area="Grid", starts_at="2026-09-08T09:00", ends_at="2026-09-08T17:00")
    contractors.sign_in(conn, ACTOR, "P3", "W1", at="2026-09-08T09:05")
    with pytest.raises(StateError) as caught:
        contractors.cancel_permit(conn, ACTOR, "P3")
    assert caught.value.code == "contractor_permit_workers_on_site"
    with pytest.raises(StateError):
        contractors.expire_permit(conn, ACTOR, "P3", at="2026-09-08T18:00")
    contractors.sign_out(conn, ACTOR, "P3", "W1", at="2026-09-08T17:45")
    done = contractors.complete_permit(conn, ACTOR, "P3", at="2026-09-08T17:50")
    assert done["overrun_minutes"] == 45
    assert done["early_finish"] is False


# ------------------------------------------------------------------- reports


def test_expiry_report(conn: sqlite3.Connection) -> None:
    stocked(conn)
    worker(conn, "w3", induction_on=None, card_number="CSCS-W3")
    report = contractors.expiry_report(conn, as_of="2026-12-10", within_days=30)
    assert report["document_count"] == 5
    assert report["expired_documents"] == 0
    assert report["induction_count"] == 1  # W3 never inducted
    assert report["inductions"][0]["code"] == "W3"
    later = contractors.expiry_report(conn, as_of="2027-01-15", within_days=30)
    assert later["expired_documents"] == 5
    quiet = contractors.expiry_report(conn, as_of="2026-09-07", within_days=30)
    assert quiet["document_count"] == 0
    with pytest.raises(ValidationError):
        contractors.expiry_report(conn, as_of="2026-09-07", within_days=999)


def test_compliance_report(conn: sqlite3.Connection) -> None:
    stocked(conn)
    company(conn, "beta", name="Beta Builders", trade="building")
    document(conn, "b1", "public_liability_insurance", "BETA", coverage_cents=10_000_000)
    document(conn, "b2", "risk_assessment", "BETA", valid_to_on="2026-06-30")
    report = contractors.compliance_report(conn, as_of="2026-09-07")
    assert report["company_count"] == 2
    assert report["compliant_count"] == 1
    assert report["noncompliant_approved"] == 1
    beta = next(item for item in report["companies"] if item["company_code"] == "BETA")
    assert beta["underinsured_kinds"] == ["public_liability_insurance"]
    assert beta["expired_kinds"] == ["risk_assessment"]
    assert set(beta["missing_kinds"]) == {"employers_liability", "method_statement"}
    assert beta["licence_state"] == "missing"
    acme = next(item for item in report["companies"] if item["company_code"] == "ACME")
    assert acme["compliant"] is True
    assert acme["inducted_workers"] == 2
    assert acme["licence_state"] == "valid"
    contractors.set_company_status(conn, ACTOR, "BETA", "suspended")
    report = contractors.compliance_report(conn, as_of="2026-09-07")
    assert report["noncompliant_approved"] == 0


def test_permit_board(conn: sqlite3.Connection) -> None:
    stocked(conn)
    worker(conn, "w3")
    issued(conn, "p1")
    permit(
        conn,
        "p2",
        kind="general",
        area="Foyer",
        isolations="",
        precautions="",
        description="Paint",
    )
    contractors.add_permit_worker(conn, ACTOR, "P2", "W2")
    contractors.issue_permit(conn, ACTOR, "P2", at="2026-09-07T08:30")
    permit(conn, "p3", area="Grid", starts_at="2026-09-08T09:00", ends_at="2026-09-08T17:00")
    contractors.add_permit_worker(conn, ACTOR, "P3", "W3")
    contractors.issue_permit(conn, ACTOR, "P3", at="2026-09-07T08:30")
    contractors.sign_in(conn, ACTOR, "P1", "W1", at="2026-09-07T09:05")
    board = contractors.permit_board(conn, at="2026-09-07T10:00")
    assert board["permit_count"] == 2
    assert board["live_now"] == 2
    assert board["workers_on_site"] == 1
    assert board["never_signed_in"] == 1
    assert board["overdue"] == 0
    assert board["area_conflicts"] == 0
    late = contractors.permit_board(conn, at="2026-09-07T18:00")
    assert late["overdue"] == 1
    assert late["live_now"] == 0


def test_board_rechecks_conflicts(conn: sqlite3.Connection) -> None:
    # Issue rules prevent conflicts, so plant one directly to prove
    # the board re-checks rather than trusting issue-time state.
    stocked(conn)
    issued(conn, "p1")
    permit(
        conn,
        "p2",
        kind="confined_space",
        description="Pit",
        isolations="Ventilation",
        precautions="Rescue kit",
    )
    contractors.add_permit_worker(conn, ACTOR, "P2", "W2")
    conn.execute(
        "UPDATE contractor_permits SET status = 'issued',"
        " issued_at = '2026-09-07T08:30' WHERE code = 'P2'"
    )
    board = contractors.permit_board(conn, at="2026-09-07T10:00")
    assert board["area_conflicts"] == 1
    rows = {item["code"]: item for item in board["permits"]}
    assert rows["P1"]["conflicts_with"] == ["P2"]
    assert rows["P2"]["conflicts_with"] == ["P1"]


def test_digest(conn: sqlite3.Connection) -> None:
    stocked(conn)
    issued(conn, "p1")
    permit(
        conn,
        "p2",
        kind="general",
        area="Foyer",
        isolations="",
        precautions="",
        description="Paint",
    )
    contractors.add_permit_worker(conn, ACTOR, "P2", "W2")
    contractors.issue_permit(conn, ACTOR, "P2", at="2026-09-07T08:30")
    contractors.sign_in(conn, ACTOR, "P1", "W1", at="2026-09-07T09:05")
    digest = contractors.digest(conn, at="2026-09-07T18:00")
    assert digest["approved_companies"] == 1
    assert digest["live_permits"] == 2
    assert digest["workers_on_site"] == 1
    assert digest["overdue_active"] == 1
    assert digest["never_signed_in"] == 1
    assert digest["noncompliant_approved"] == 0
    assert digest["attention_count"] == 2
    quiet = contractors.digest(conn, at="2026-09-06T09:00")
    assert quiet["attention_count"] == 0


def test_schema_and_export_tables(conn: sqlite3.Connection) -> None:
    assert SCHEMA_VERSION >= 81
    assert current_version(conn) == SCHEMA_VERSION
    assert [number for number, _script in MIGRATIONS] == list(range(1, SCHEMA_VERSION + 1))
    for table in (
        "contractor_companies",
        "contractor_documents",
        "contractor_workers",
        "contractor_permits",
        "contractor_permit_workers",
    ):
        assert table in portability.EXPORT_TABLES
    stocked(conn)
    issued(conn)
    exported = portability.build_export(conn)
    assert exported["tables"]["contractor_companies"][0]["code"] == "ACME"
    assert exported["tables"]["contractor_permits"][0]["code"] == "P1"
    assert len(exported["tables"]["contractor_permit_workers"]) == 1


# ----------------------------------------------------------------------- CLI


def test_cli_flow(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("contractor", "company-add", "acme", "Acme Electrical", "electrical") == 0
    assert "approved onto the site list" in capsys.readouterr().out
    for code, kind, extra in (
        ("d1", "public_liability_insurance", ("--coverage", "2000000")),
        ("d2", "employers_liability", ("--coverage", "1000000")),
        ("d3", "risk_assessment", ()),
        ("d4", "method_statement", ()),
        ("d5", "licence", ()),
    ):
        assert (
            run(
                "contractor",
                "document-add",
                code,
                "ACME",
                kind,
                f"REF-{code}",
                "2026-01-01",
                "2026-12-31",
                *extra,
            )
            == 0
        )
        capsys.readouterr()
    assert (
        run(
            "contractor",
            "document-add",
            "d6",
            "ACME",
            "licence",
            "REF-D6",
            "2026-06-01",
            "2027-05-31",
        )
        == 0
    )
    assert "Supersedes D5" in capsys.readouterr().out
    assert run("contractor", "companies") == 0
    assert "ACME" in capsys.readouterr().out
    assert run("contractor", "company-show", "ACME") == 0
    capsys.readouterr()
    assert run("contractor", "documents", "--company", "ACME", "--status", "current") == 0
    assert "D6" in capsys.readouterr().out
    assert run("contractor", "document-show", "D1") == 0
    assert "House minimum cover" in capsys.readouterr().out
    assert (
        run(
            "contractor",
            "worker-add",
            "w1",
            "ACME",
            "Wanda Volt",
            "--role",
            "electrician",
            "--card-number",
            "CSCS1",
            "--card-expires-on",
            "2027-06-01",
            "--induction-on",
            "2026-08-01",
        )
        == 0
    )
    assert "inducted to 2027-08-01" in capsys.readouterr().out
    assert run("contractor", "worker-add", "w2", "ACME", "Will Wire") == 0
    assert "not yet inducted" in capsys.readouterr().out
    assert run("contractor", "worker-induct", "W2", "2026-08-15") == 0
    capsys.readouterr()
    assert run("contractor", "worker-card", "W2", "CSCS2", "2027-06-01") == 0
    capsys.readouterr()
    assert run("contractor", "workers", "--company", "ACME") == 0
    assert "Wanda Volt" in capsys.readouterr().out
    assert run("contractor", "worker-show", "W1") == 0
    capsys.readouterr()
    assert (
        run(
            "contractor",
            "permit-add",
            "p1",
            "ACME",
            "Stage left",
            "electrical",
            "Rewire dimmers",
            "2026-09-07T09:00",
            "2026-09-07T17:00",
            "--isolations",
            "DB2 locked off",
        )
        == 0
    )
    assert "drafted" in capsys.readouterr().out
    assert run("contractor", "permit-worker-add", "P1", "W1") == 0
    capsys.readouterr()
    assert run("contractor", "permit-worker-add", "P1", "W2") == 0
    capsys.readouterr()
    assert run("contractor", "permit-worker-remove", "P1", "W2") == 0
    assert "struck from" in capsys.readouterr().out
    assert run("contractor", "permit-issue", "P1", "2026-09-07T08:30") == 0
    assert "issued by" in capsys.readouterr().out
    assert run("contractor", "permits", "--status", "issued") == 0
    assert "P1" in capsys.readouterr().out
    assert run("contractor", "permit-sign-in", "P1", "W1", "2026-09-07T09:05") == 0
    assert "1 on site" in capsys.readouterr().out
    assert run("contractor", "board", "2026-09-07T10:00") == 0
    assert "1 live now" in capsys.readouterr().out
    assert run("contractor", "permit-complete", "P1", "2026-09-07T16:00") == 1
    capsys.readouterr()
    assert run("contractor", "permit-sign-out", "P1", "W1", "2026-09-07T16:00") == 0
    capsys.readouterr()
    assert run("contractor", "permit-complete", "P1", "2026-09-07T16:05") == 0
    assert "completed at" in capsys.readouterr().out
    assert run("contractor", "permit-show", "P1") == 0
    assert "early finish" in capsys.readouterr().out
    assert run("contractor", "compliance-report", "2026-09-07") == 0
    assert "1 of 1" in capsys.readouterr().out
    assert run("contractor", "expiry-report", "2026-09-07") == 0
    capsys.readouterr()
    assert run("contractor", "expiry-report", "2026-12-10") == 1
    assert "expiring" in capsys.readouterr().out
    assert run("contractor", "digest", "2026-09-07T17:00") == 0
    capsys.readouterr()
    assert run("contractor", "worker-status", "W2", "suspended") == 0
    capsys.readouterr()
    assert run("contractor", "company-status", "ACME", "suspended") == 0
    assert "now suspended" in capsys.readouterr().out
    assert run("--json", "contractor", "permit-show", "P1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "completed"
    assert payload["worker_codes"] == ["W1"]
    assert run("contractor", "permit-show", "NOPE") == 1
    capsys.readouterr()
    assert run("contractor", "company-add", "beta", "Beta", "building", actor=None) == 2
    capsys.readouterr()
    assert (
        run(
            "contractor",
            "permit-add",
            "p9",
            "ACME",
            "Grid",
            "hot_works",
            "Weld",
            "2026-09-08T09:00",
            "2026-09-08T17:00",
            "--precautions",
            "Extinguisher",
        )
        == 2
    )
    capsys.readouterr()
