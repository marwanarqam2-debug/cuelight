"""Production archive: accession, conservation, loans, digitisation."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import archive
from cuelight.db import SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house

CHECKSUM = "a" * 64
OTHER = "Ruth Archivist"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    archive.add_location(
        conn,
        ACTOR,
        code="store1",
        name="Archive store",
        kind="store",
        capacity_items=3,
        venue_code="GRAND",
        climate_controlled=True,
    )
    archive.add_location(
        conn, ACTOR, code="strong", name="Strongroom", kind="strongroom", capacity_items=10
    )
    return conn


def add_item(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "title": "Hamlet prompt book",
        "kind": "prompt_book",
        "location_code": "STORE1",
        "acquired_on": "2026-09-01",
        "production_code": "HAMLET",
        "condition_grade": "good",
    }
    values.update(overrides)
    return archive.add_item(conn, ACTOR, **values)  # type: ignore[arg-type]


def valuable(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "title": "Original set design",
        "kind": "design",
        "location_code": "STRONG",
        "acquired_on": "2026-09-02",
        "source_kind": "donation",
        "donor_name": "The Designer Estate",
        "provenance": "Designer's studio sale",
        "appraisal_cents": 900_000,
        "appraiser": "Val Valuer",
    }
    values.update(overrides)
    return archive.add_item(conn, ACTOR, **values)  # type: ignore[arg-type]


def loan_for(conn: sqlite3.Connection, accession: str, **overrides: object) -> dict:
    values: dict[str, object] = {
        "borrower": "City Museum",
        "purpose": "exhibition",
        "requested_on": "2026-10-01",
        "planned_out_on": "2026-11-01",
        "due_on": "2027-01-31",
        "contact_email": "loans@museum.example",
    }
    values.update(overrides)
    return archive.request_loan(conn, ACTOR, accession, **values)  # type: ignore[arg-type]


def test_schema_and_accession_sequence(house: sqlite3.Connection) -> None:
    assert SCHEMA_VERSION >= 51
    assert current_version(house) == SCHEMA_VERSION
    first = add_item(house)
    second = valuable(house)
    last_year = add_item(house, title="Old poster", kind="poster", acquired_on="2025-05-01")
    assert first["accession_number"] == "2026.001"
    assert second["accession_number"] == "2026.002"
    assert last_year["accession_number"] == "2025.001"
    assert second["insurance_cents"] == 900_000  # defaults to appraisal
    assert second["production_code"] is None
    assert archive.get_item(house, "2026.001")["title"] == "Hamlet prompt book"
    with pytest.raises(NotFoundError):
        archive.get_item(house, "2026.099")
    with pytest.raises(ValidationError):  # donation without a donor
        add_item(house, title="Gift", source_kind="donation")
    with pytest.raises(ValidationError):  # appraisal without an appraiser
        add_item(house, title="Priced", appraisal_cents=100)
    with pytest.raises(ValidationError):
        add_item(house, kind="spaceship")
    listed = archive.list_items(house, production_code="HAMLET")
    assert [i["accession_number"] for i in listed] == ["2025.001", "2026.001"]


def test_location_capacity_and_closure(house: sqlite3.Connection) -> None:
    for index in range(3):
        add_item(house, title=f"Programme {index}", kind="programme")
    location = archive.get_location(house, "store1")
    assert location["occupancy"] == 3
    assert location["free_spaces"] == 0
    assert location["climate_controlled"] is True
    with pytest.raises(ConflictError):  # full
        add_item(house, title="One too many", kind="poster")
    with pytest.raises(StateError):  # occupied locations stay open
        archive.set_location_status(house, ACTOR, "STORE1", "closed")
    moved = archive.move_item(house, ACTOR, "2026.001", location_code="STRONG")
    assert moved["location_code"] == "STRONG"
    with pytest.raises(ConflictError):  # already there
        archive.move_item(house, ACTOR, "2026.001", location_code="STRONG")
    archive.move_item(house, ACTOR, "2026.002", location_code="STRONG")
    archive.move_item(house, ACTOR, "2026.003", location_code="STRONG")
    closed = archive.set_location_status(house, ACTOR, "STORE1", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError):  # nothing into a closed store
        add_item(house, title="Late poster", kind="poster")
    with pytest.raises(ConflictError):
        archive.add_location(house, ACTOR, code="STORE1", name="Again", capacity_items=1)


def test_appraisal_and_condition_checks(house: sqlite3.Connection) -> None:
    item = valuable(house)
    accession = str(item["accession_number"])
    appraisal = archive.appraise_item(
        house,
        ACTOR,
        accession,
        appraised_on="2026-10-01",
        appraiser="Val Valuer",
        value_cents=1_200_000,
        insurance_cents=1_000_000,
        method="comparable sales",
    )
    assert appraisal["value_cents"] == 1_200_000
    refreshed = archive.get_item(house, accession)
    assert refreshed["appraisal_cents"] == 1_200_000
    assert refreshed["underinsured"] is True
    assert len(archive.list_appraisals(house, accession)) == 1
    check = archive.record_condition_check(
        house,
        ACTOR,
        accession,
        checked_on="2026-10-02",
        condition_grade="fair",
        checker=OTHER,
        notes="Foxing at the edges",
    )
    assert check["condition_grade"] == "fair"
    assert archive.get_item(house, accession)["condition_grade"] == "fair"
    with pytest.raises(ValidationError):  # before acquisition
        archive.record_condition_check(
            house,
            ACTOR,
            accession,
            checked_on="2026-01-01",
            condition_grade="good",
            checker=OTHER,
        )


def test_conservation_lifecycle(house: sqlite3.Connection) -> None:
    item = add_item(house, condition_grade="poor")
    accession = str(item["accession_number"])
    treatment = archive.propose_treatment(
        house,
        ACTOR,
        accession,
        kind="repair",
        proposed_on="2026-09-10",
        estimated_cost_cents=45_000,
    )
    assert treatment["condition_before"] == "poor"
    with pytest.raises(ConflictError):  # one live treatment per item
        archive.propose_treatment(
            house, ACTOR, accession, kind="cleaning", proposed_on="2026-09-11"
        )
    with pytest.raises(StateError):  # must approve before starting
        archive.start_treatment(
            house, ACTOR, int(treatment["id"]), started_on="2026-09-12", conservator="Con"
        )
    archive.approve_treatment(house, ACTOR, int(treatment["id"]))
    with pytest.raises(ValidationError):  # conservator required
        archive.start_treatment(house, ACTOR, int(treatment["id"]), started_on="2026-09-12")
    started = archive.start_treatment(
        house,
        ACTOR,
        int(treatment["id"]),
        started_on="2026-09-12",
        conservator="Con Servator",
    )
    assert started["status"] == "in_progress"
    assert archive.get_item(house, accession)["status"] == "in_conservation"
    with pytest.raises(StateError):  # no cancelling work under way
        archive.cancel_treatment(house, ACTOR, int(treatment["id"]), cancelled_on="2026-09-13")
    with pytest.raises(StateError):  # nor lending it meanwhile
        loan_for(house, accession)
    done = archive.complete_treatment(
        house,
        ACTOR,
        int(treatment["id"]),
        completed_on="2026-10-01",
        actual_cost_cents=52_500,
        condition_after="good",
    )
    assert done["actual_cost_cents"] == 52_500
    refreshed = archive.get_item(house, accession)
    assert refreshed["status"] == "held"
    assert refreshed["condition_grade"] == "good"
    backlog = archive.conservation_backlog_report(house, on="2026-10-02")
    assert backlog["open"] == 0


def test_loan_insurance_threshold_and_return_damage(house: sqlite3.Connection) -> None:
    item = valuable(house)  # $9,000: above the $5,000 threshold
    accession = str(item["accession_number"])
    loan = loan_for(house, accession, fee_cents=25_000)
    with pytest.raises(ValidationError):  # insurance reference required
        archive.approve_loan(house, ACTOR, int(loan["id"]), insurance_cents=900_000)
    with pytest.raises(ValidationError):  # cover below insured value
        archive.approve_loan(
            house,
            ACTOR,
            int(loan["id"]),
            insurance_cents=800_000,
            insurance_reference="POL-1",
        )
    approved = archive.approve_loan(
        house,
        ACTOR,
        int(loan["id"]),
        insurance_cents=900_000,
        insurance_reference="POL-1",
    )
    assert approved["status"] == "approved"
    out = archive.checkout_loan(house, ACTOR, int(loan["id"]), out_on="2026-11-01")
    assert out["condition_out"] == "good"
    assert archive.get_item(house, accession)["status"] == "on_loan"
    overdue = archive.overdue_loans_report(house, on="2027-02-15")
    assert [entry["id"] for entry in overdue] == [loan["id"]]
    assert overdue[0]["days_overdue"] == 15
    with pytest.raises(ValidationError):  # worse condition needs notes
        archive.return_loan(
            house, ACTOR, int(loan["id"]), returned_on="2027-02-20", condition_in="fair"
        )
    returned = archive.return_loan(
        house,
        ACTOR,
        int(loan["id"]),
        returned_on="2027-02-20",
        condition_in="fair",
        damage_notes="Corner creased in transit",
    )
    assert returned["days_late"] == 20
    refreshed = archive.get_item(house, accession)
    assert refreshed["status"] == "held"
    assert refreshed["condition_grade"] == "fair"
    assert archive.overdue_loans_report(house, on="2027-02-21") == []


def test_loan_overlap_fragile_and_reject(house: sqlite3.Connection) -> None:
    item = add_item(house)
    accession = str(item["accession_number"])
    first = loan_for(house, accession)
    second = loan_for(house, accession, borrower="Regional Gallery")
    archive.approve_loan(house, ACTOR, int(first["id"]))
    with pytest.raises(ConflictError):  # same weeks, already committed
        archive.approve_loan(house, ACTOR, int(second["id"]))
    rejected = archive.reject_loan(
        house, ACTOR, int(second["id"]), note="Already promised elsewhere"
    )
    assert rejected["status"] == "rejected"
    with pytest.raises(ConflictError):  # request into committed weeks
        loan_for(house, accession, borrower="Third Museum")
    archive.cancel_loan(house, ACTOR, int(first["id"]))
    later = loan_for(
        house,
        accession,
        requested_on="2026-10-05",
        planned_out_on="2027-03-01",
        due_on="2027-05-01",
    )
    assert later["status"] == "requested"
    fragile = add_item(
        house,
        title="Silk banner",
        kind="costume_of_record",
        condition_grade="fragile",
        location_code="STRONG",
    )
    with pytest.raises(StateError):  # fragile items do not travel
        loan_for(house, str(fragile["accession_number"]))
    with pytest.raises(ValidationError):  # over-long loan
        loan_for(
            house,
            accession,
            requested_on="2026-10-06",
            planned_out_on="2027-06-01",
            due_on="2028-07-01",
        )


def test_digitisation_jobs_and_coverage(house: sqlite3.Connection) -> None:
    item = add_item(house)
    accession = str(item["accession_number"])
    add_item(house, title="Poster", kind="poster", location_code="STRONG")
    job = archive.queue_digitisation(
        house, ACTOR, accession, format="pdf", queued_on="2026-09-15", priority=1
    )
    with pytest.raises(ConflictError):  # one live job per item
        archive.queue_digitisation(house, ACTOR, accession, format="tiff", queued_on="2026-09-16")
    with pytest.raises(StateError):  # start before completing
        archive.complete_digitisation(
            house,
            ACTOR,
            int(job["id"]),
            completed_on="2026-09-20",
            file_uri="archive://hamlet.pdf",
            checksum_sha256=CHECKSUM,
            file_bytes=1234,
        )
    archive.start_digitisation(
        house, ACTOR, int(job["id"]), started_on="2026-09-17", operator="Dee Scanner"
    )
    with pytest.raises(ValidationError):  # checksum must be real
        archive.complete_digitisation(
            house,
            ACTOR,
            int(job["id"]),
            completed_on="2026-09-20",
            file_uri="archive://hamlet.pdf",
            checksum_sha256="not-a-checksum",
            file_bytes=1234,
        )
    done = archive.complete_digitisation(
        house,
        ACTOR,
        int(job["id"]),
        completed_on="2026-09-20",
        file_uri="archive://hamlet.pdf",
        checksum_sha256=CHECKSUM.upper(),
        file_bytes=4_096_000,
        pages=212,
    )
    assert done["checksum_sha256"] == CHECKSUM
    assert archive.get_item(house, accession)["digitised"] is True
    coverage = archive.digitisation_coverage_report(house)
    assert coverage["items"] == 2
    assert coverage["digitised"] == 1
    assert coverage["coverage_pct"] == 50.0
    failed = archive.queue_digitisation(
        house, ACTOR, accession, format="tiff", queued_on="2026-09-21"
    )
    archive.fail_digitisation(house, ACTOR, int(failed["id"]), reason="Scanner bed too small")
    requeued = archive.queue_digitisation(
        house, ACTOR, accession, format="tiff", queued_on="2026-09-22"
    )
    archive.cancel_digitisation(house, ACTOR, int(requeued["id"]))


def test_access_requests_rules_and_seats(house: sqlite3.Connection) -> None:
    restricted = add_item(
        house,
        title="Letters",
        kind="correspondence",
        access_level="restricted",
        location_code="STRONG",
    )
    accession = str(restricted["accession_number"])
    request = archive.request_access(
        house,
        ACTOR,
        accession,
        researcher_name="Dr Reader",
        researcher_email="reader@uni.example",
        purpose="Hamlet staging history",
        requested_on="2026-10-01",
        visit_on="2026-10-10",
        institution="City University",
    )
    with pytest.raises(StateError):  # restricted means supervised
        archive.decide_access(house, ACTOR, int(request["id"]), approved=True)
    approved = archive.decide_access(
        house, ACTOR, int(request["id"]), approved=True, supervised=True
    )
    assert approved["supervised"] is True
    done = archive.complete_access(house, ACTOR, int(request["id"]), completed_on="2026-10-10")
    assert done["status"] == "completed"
    closed = add_item(
        house,
        title="Sealed diary",
        kind="manuscript",
        access_level="closed",
        location_code="STRONG",
    )
    sealed = archive.request_access(
        house,
        ACTOR,
        str(closed["accession_number"]),
        researcher_name="Nosy Parker",
        researcher_email="nosy@example.com",
        purpose="Curiosity",
        requested_on="2026-10-01",
        visit_on="2026-10-10",
    )
    with pytest.raises(StateError):  # closed material is never approved
        archive.decide_access(house, ACTOR, int(sealed["id"]), approved=True, supervised=True)
    denied = archive.decide_access(
        house, ACTOR, int(sealed["id"]), approved=False, note="Closed until 2050"
    )
    assert denied["status"] == "denied"
    open_item = add_item(house, title="Programme", kind="programme")
    for index in range(archive.READING_ROOM_SEATS):
        visit = archive.request_access(
            house,
            ACTOR,
            str(open_item["accession_number"]),
            researcher_name=f"Reader {index}",
            researcher_email=f"reader{index}@example.com",
            purpose="Research",
            requested_on="2026-10-01",
            visit_on="2026-10-12",
        )
        archive.decide_access(house, ACTOR, int(visit["id"]), approved=True)
    extra = archive.request_access(
        house,
        ACTOR,
        str(open_item["accession_number"]),
        researcher_name="Late Reader",
        researcher_email="late@example.com",
        purpose="Research",
        requested_on="2026-10-01",
        visit_on="2026-10-12",
    )
    with pytest.raises(ConflictError):  # reading room full that day
        archive.decide_access(house, ACTOR, int(extra["id"]), approved=True)


def test_deaccession_live_check_refuses_unlisted_table(
    house: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The live-work checks interpolate only the table name, checked
    # against the module allowlist; statuses are bound parameters.
    # A table outside the allowlist is refused before any SQL runs
    # and leaves the item untouched.
    item = add_item(house, title="Spare programme", kind="programme")
    accession = str(item["accession_number"])
    monkeypatch.setattr(
        archive,
        "_LIVE_CHECKS",
        (("archive_items; DROP TABLE archive_items", ("held",), "anything"),),
    )
    with pytest.raises(ValidationError) as caught:
        archive.propose_deaccession(
            house,
            ACTOR,
            accession,
            reason_kind="duplicate",
            reason="Third copy",
            proposed_on="2026-10-02",
        )
    assert caught.value.code == "bad_identifier"
    assert archive.get_item(house, accession)["status"] == "held"
    assert archive.list_deaccessions(house) == []


def test_deaccession_workflow(house: sqlite3.Connection) -> None:
    item = add_item(house, title="Duplicate programme", kind="programme")
    accession = str(item["accession_number"])
    loan = loan_for(house, accession)
    with pytest.raises(ConflictError):  # live loan blocks deaccession
        archive.propose_deaccession(
            house,
            ACTOR,
            accession,
            reason_kind="duplicate",
            reason="Third copy",
            proposed_on="2026-10-02",
        )
    archive.approve_loan(house, ACTOR, int(loan["id"]))
    archive.checkout_loan(house, ACTOR, int(loan["id"]), out_on="2026-11-01")
    with pytest.raises(StateError):  # never while on loan
        archive.propose_deaccession(
            house,
            ACTOR,
            accession,
            reason_kind="duplicate",
            reason="Third copy",
            proposed_on="2026-11-02",
        )
    archive.return_loan(
        house, ACTOR, int(loan["id"]), returned_on="2026-12-01", condition_in="good"
    )
    proposal = archive.propose_deaccession(
        house,
        ACTOR,
        accession,
        reason_kind="duplicate",
        reason="Third copy; two retained",
        proposed_on="2026-12-02",
    )
    assert archive.get_item(house, accession)["status"] == "deaccession_pending"
    with pytest.raises(StateError):  # no self-approval
        archive.decide_deaccession(
            house, ACTOR, int(proposal["id"]), approved=True, decided_on="2026-12-03"
        )
    rejected = archive.decide_deaccession(
        house, OTHER, int(proposal["id"]), approved=False, decided_on="2026-12-03"
    )
    assert rejected["status"] == "rejected"
    assert archive.get_item(house, accession)["status"] == "held"
    again = archive.propose_deaccession(
        house,
        ACTOR,
        accession,
        reason_kind="duplicate",
        reason="Third copy; two retained",
        proposed_on="2026-12-04",
    )
    archive.decide_deaccession(
        house, OTHER, int(again["id"]), approved=True, decided_on="2026-12-05"
    )
    with pytest.raises(ValidationError):  # a sale records proceeds
        archive.complete_deaccession(
            house,
            ACTOR,
            int(again["id"]),
            completed_on="2026-12-06",
            method="sale",
            recipient="Collector",
        )
    completed = archive.complete_deaccession(
        house,
        ACTOR,
        int(again["id"]),
        completed_on="2026-12-06",
        method="sale",
        recipient="Collector",
        proceeds_cents=1_500,
    )
    assert completed["proceeds_cents"] == 1_500
    assert archive.get_item(house, accession)["status"] == "deaccessioned"
    assert archive.get_location(house, "STORE1")["occupancy"] == 0


def test_reports(house: sqlite3.Connection) -> None:
    add_item(house)
    design = valuable(house, insurance_cents=100_000)
    add_item(house, title="Unvalued poster", kind="poster", location_code="STRONG")
    treatment_item = add_item(
        house,
        title="Torn costume",
        kind="costume_of_record",
        condition_grade="fragile",
        location_code="STRONG",
    )
    archive.propose_treatment(
        house,
        ACTOR,
        str(treatment_item["accession_number"]),
        kind="stabilisation",
        proposed_on="2026-09-20",
        estimated_cost_cents=30_000,
    )
    holdings = archive.holdings_report(house)
    assert holdings["items"] == 4
    assert holdings["held"] == 4
    assert holdings["insurance_cents"] == 100_000
    kinds = {row["kind"]: row["items"] for row in holdings["by_kind"]}
    assert kinds["design"] == 1
    productions = {row["production_code"]: row["items"] for row in holdings["by_production"]}
    assert productions["HAMLET"] == 3
    insurance = archive.insurance_report(house)
    assert insurance["underinsured"] == 1
    assert [i["accession_number"] for i in insurance["exposed"]] == [design["accession_number"]]
    backlog = archive.conservation_backlog_report(house, on="2026-10-20")
    assert backlog["open"] == 1
    assert backlog["estimated_cost_cents"] == 30_000
    assert backlog["held_poor_or_fragile"] == 1
    assert backlog["treatments"][0]["age_days"] == 30


def test_archive_cli_round_trip(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert (
        run(
            "archive",
            "location-add",
            "store1",
            "Archive store",
            "5",
            "--venue",
            "GRAND",
            "--climate",
        )
        == 0
    )
    assert (
        run(
            "archive",
            "item-add",
            "Hamlet prompt book",
            "prompt_book",
            "STORE1",
            "2026-09-01",
            "--production",
            "HAMLET",
            "--appraisal",
            "9000.00",
            "--appraiser",
            "Val Valuer",
        )
        == 0
    )
    assert "2026.001" in capsys.readouterr().out
    assert run("archive", "item-list", "--production", "HAMLET") == 0
    assert run("archive", "item-show", "2026.001") == 0
    assert (
        run(
            "archive",
            "loan-request",
            "2026.001",
            "City Museum",
            "exhibition",
            "2026-10-01",
            "2026-11-01",
            "2027-01-31",
        )
        == 0
    )
    # Above the threshold: approval without insurance is refused.
    assert run("archive", "loan-approve", "1") == 2
    assert (
        run(
            "archive",
            "loan-approve",
            "1",
            "--insurance",
            "9000.00",
            "--insurance-ref",
            "POL-1",
        )
        == 0
    )
    assert run("archive", "loan-checkout", "1", "2026-11-01") == 0
    assert run("archive", "overdue-loans", "2027-02-15") == 0
    assert "City Museum" in capsys.readouterr().out
    assert run("archive", "loan-return", "1", "2027-02-20", "good") == 0
    assert (
        run(
            "archive",
            "digitisation-queue",
            "2026.001",
            "pdf",
            "2026-09-15",
            "--operator",
            "Dee Scanner",
        )
        == 0
    )
    assert run("archive", "digitisation-start", "1", "2026-09-16") == 0
    assert (
        run(
            "archive",
            "digitisation-complete",
            "1",
            "2026-09-20",
            "archive://hamlet.pdf",
            CHECKSUM,
            "4096000",
            "--pages",
            "212",
        )
        == 0
    )
    assert run("archive", "holdings") == 0
    assert run("archive", "insurance") == 0
    assert run("archive", "digitisation-coverage") == 0
    assert run("archive", "conservation-backlog", "2026-10-01") == 0
    assert run("archive", "location-add", "strong", "Strongroom", "5") == 0
    assert run("archive", "location-list") == 0
    assert (
        run(
            "archive",
            "item-condition",
            "2026.001",
            "2026-10-02",
            "fair",
            "Ruth Archivist",
        )
        == 0
    )
    assert (
        run(
            "archive",
            "item-appraise",
            "2026.001",
            "2026-10-01",
            "Val Valuer",
            "9500.00",
        )
        == 0
    )
    assert run("archive", "appraisal-list", "2026.001") == 0
    assert (
        run(
            "archive",
            "treatment-propose",
            "2026.001",
            "cleaning",
            "2026-10-03",
            "--estimate",
            "100.00",
        )
        == 0
    )
    assert run("archive", "treatment-approve", "1") == 0
    assert (
        run(
            "archive",
            "treatment-start",
            "1",
            "2026-10-04",
            "--conservator",
            "Con Servator",
        )
        == 0
    )
    assert run("archive", "treatment-complete", "1", "2026-10-05", "90.00", "good") == 0
    assert run("archive", "treatment-list") == 0
    assert (
        run(
            "archive",
            "access-request",
            "2026.001",
            "Dr Reader",
            "reader@uni.example",
            "Research",
            "2026-10-01",
            "2026-10-10",
        )
        == 0
    )
    assert run("archive", "access-approve", "1") == 0
    assert run("archive", "access-complete", "1", "2026-10-10") == 0
    assert run("archive", "access-list") == 0
    assert run("archive", "digitisation-queue", "2026.001", "tiff", "2026-10-06") == 0
    assert run("archive", "digitisation-fail", "2", "--reason", "Scanner busy") == 0
    assert run("archive", "digitisation-queue", "2026.001", "tiff", "2026-10-07") == 0
    assert run("archive", "digitisation-cancel", "3") == 0
    assert run("archive", "digitisation-list") == 0
    assert (
        run(
            "archive",
            "loan-request",
            "2026.001",
            "Gallery",
            "display",
            "2026-10-01",
            "2027-03-01",
            "2027-04-01",
        )
        == 0
    )
    assert run("archive", "loan-reject", "2", "--note", "Too soon") == 0
    assert (
        run(
            "archive",
            "loan-request",
            "2026.001",
            "Gallery",
            "display",
            "2026-10-01",
            "2027-03-01",
            "2027-04-01",
        )
        == 0
    )
    assert run("archive", "loan-cancel", "3") == 0
    assert run("archive", "loan-list") == 0
    assert run("archive", "loan-show", "1") == 0
    assert run("archive", "item-move", "2026.001", "STRONG") == 0
    assert run("archive", "location-status", "STORE1", "closed") == 0
    assert (
        run(
            "archive",
            "deaccession-propose",
            "2026.001",
            "duplicate",
            "Second copy",
            "2027-03-01",
        )
        == 0
    )
    assert run("archive", "deaccession-approve", "1", "2027-03-02", actor=OTHER) == 0
    assert (
        run(
            "archive",
            "deaccession-complete",
            "1",
            "2027-03-03",
            "transfer",
            "--recipient",
            "City Museum",
        )
        == 0
    )
    assert run("archive", "deaccession-list") == 0
    assert run("archive", "item-add", "Poster", "poster", "STRONG", "2026-09-03") == 0
    assert run("archive", "treatment-propose", "2026.002", "framing", "2027-03-04") == 0
    assert run("archive", "treatment-cancel", "2", "2027-03-05") == 0
    assert (
        run(
            "archive",
            "access-request",
            "2026.002",
            "Dr Reader",
            "reader@uni.example",
            "Research",
            "2027-03-04",
            "2027-03-10",
        )
        == 0
    )
    assert run("archive", "access-deny", "2", "--note", "Not yet") == 0
    assert (
        run(
            "archive",
            "access-request",
            "2026.002",
            "Dr Reader",
            "reader@uni.example",
            "Research",
            "2027-03-04",
            "2027-03-11",
        )
        == 0
    )
    assert run("archive", "access-cancel", "3") == 0
    assert (
        run(
            "archive",
            "deaccession-propose",
            "2026.002",
            "duplicate",
            "Spare",
            "2027-03-06",
        )
        == 0
    )
    assert run("archive", "deaccession-reject", "2", "2027-03-07", actor=OTHER) == 0
    # Mutations need an actor; unknown items are a negative answer.
    assert run("archive", "item-show", "2026.099") == 1
    assert run("archive", "location-add", "x1", "Nope", "1", actor=None) == 2


def test_lists_filters_and_cancels(house: sqlite3.Connection) -> None:
    item = add_item(house)
    accession = str(item["accession_number"])
    assert [loc["code"] for loc in archive.list_locations(house, kind="store")] == ["STORE1"]
    assert len(archive.list_locations(house, status="active")) == 2
    assert archive.list_items(house, kind="poster") == []
    assert len(archive.list_items(house, status="held", location_code="STORE1")) == 1
    assert archive.list_items(house, digitised=True) == []
    assert len(archive.list_items(house, digitised=False, access_level="open")) == 1
    for getter in (
        archive.get_treatment,
        archive.get_loan,
        archive.get_digitisation,
        archive.get_access_request,
        archive.get_deaccession,
    ):
        with pytest.raises(NotFoundError):
            getter(house, 999)
    treatment = archive.propose_treatment(
        house, ACTOR, accession, kind="cleaning", proposed_on="2026-09-10"
    )
    assert archive.get_treatment(house, int(treatment["id"]))["kind"] == "cleaning"
    assert len(archive.list_treatments(house, accession_number=accession)) == 1
    assert len(archive.list_treatments(house, status="proposed", kind="cleaning")) == 1
    cancelled = archive.cancel_treatment(
        house, ACTOR, int(treatment["id"]), cancelled_on="2026-09-11"
    )
    assert cancelled["status"] == "cancelled"
    loan = loan_for(house, accession)
    assert archive.get_loan(house, int(loan["id"]))["borrower"] == "City Museum"
    assert len(archive.list_loans(house, borrower="Museum")) == 1
    assert len(archive.list_loans(house, accession_number=accession, status="requested")) == 1
    archive.cancel_loan(house, ACTOR, int(loan["id"]))
    job = archive.queue_digitisation(house, ACTOR, accession, format="jpeg", queued_on="2026-09-12")
    assert archive.get_digitisation(house, int(job["id"]))["format"] == "jpeg"
    assert len(archive.list_digitisation(house, status="queued")) == 1
    archive.cancel_digitisation(house, ACTOR, int(job["id"]))
    visit = archive.request_access(
        house,
        ACTOR,
        accession,
        researcher_name="Dr Reader",
        researcher_email="reader@uni.example",
        purpose="Research",
        requested_on="2026-10-01",
        visit_on="2026-10-10",
    )
    assert archive.get_access_request(house, int(visit["id"]))["status"] == "requested"
    assert len(archive.list_access_requests(house, visit_on="2026-10-10")) == 1
    archive.decide_access(house, ACTOR, int(visit["id"]), approved=True)
    no_show = archive.complete_access(
        house, ACTOR, int(visit["id"]), completed_on="2026-10-10", attended=False
    )
    assert no_show["status"] == "no_show"
    second = archive.request_access(
        house,
        ACTOR,
        accession,
        researcher_name="Dr Reader",
        researcher_email="reader@uni.example",
        purpose="Research",
        requested_on="2026-10-01",
        visit_on="2026-10-11",
    )
    assert archive.cancel_access(house, ACTOR, int(second["id"]))["status"] == "cancelled"
    proposal = archive.propose_deaccession(
        house,
        ACTOR,
        accession,
        reason_kind="out_of_scope",
        reason="Not our story",
        proposed_on="2026-11-01",
    )
    assert archive.get_deaccession(house, int(proposal["id"]))["status"] == "proposed"
    assert len(archive.list_deaccessions(house, status="proposed")) == 1
    with pytest.raises(ValidationError):  # proceeds only on a sale
        archive.decide_deaccession(
            house, OTHER, int(proposal["id"]), approved=True, decided_on="2026-11-02"
        )
        archive.complete_deaccession(
            house,
            ACTOR,
            int(proposal["id"]),
            completed_on="2026-11-03",
            method="transfer",
            recipient="City Museum",
            proceeds_cents=100,
        )
    done = archive.complete_deaccession(
        house,
        ACTOR,
        int(proposal["id"]),
        completed_on="2026-11-03",
        method="transfer",
        recipient="City Museum",
    )
    assert done["method"] == "transfer"
