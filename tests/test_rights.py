"""Rights licences: exclusivity, royalty maths, recoupment, payments."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import boxoffice, productions, rights, venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


def make_run(conn: sqlite3.Connection) -> tuple[int, int]:
    """Two performed nights: $200 gross, then $50 gross."""
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main House")
    venues.add_section(
        conn, ACTOR, venue_code="GRAND", stage_code="MAIN", code="stalls", name="Stalls"
    )
    venues.add_seat_row(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        row_label="A",
        seats=10,
    )
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    boxoffice.add_ticket_class(
        conn,
        ACTOR,
        production_code="HAMLET",
        code="standard",
        name="Standard",
        price_cents=5_000,
    )
    ids = []
    for day, seats in (("2026-10-01", ("A1", "A2", "A3", "A4")), ("2026-10-02", ("A1",))):
        performance = boxoffice.add_performance(
            conn,
            ACTOR,
            production_code="HAMLET",
            venue_code="GRAND",
            stage_code="MAIN",
            starts_at=f"{day}T19:30",
        )
        perf_id = int(performance["id"])
        boxoffice.set_performance_status(conn, ACTOR, perf_id, "on_sale")
        boxoffice.sell(
            conn,
            ACTOR,
            performance_id=perf_id,
            ticket_class_code="STANDARD",
            seat_refs=tuple(f"STALLS:{seat}" for seat in seats),
            buyer_name="Patron",
            now=f"{day}T10:00",
        )
        boxoffice.set_performance_status(conn, ACTOR, perf_id, "performed", now=f"{day}T23:00")
        ids.append(perf_id)
    return ids[0], ids[1]


def make_licence(conn: sqlite3.Connection, **overrides: object) -> int:
    rights.add_licensor(conn, ACTOR, code="estate", name="The Estate", kind="estate")
    terms: dict[str, object] = {
        "production_code": "HAMLET",
        "licensor_code": "ESTATE",
        "kind": "play",
        "starts_on": "2026-09-01",
        "ends_on": "2026-12-31",
        "royalty_bp": 1000,
        "minimum_per_performance_cents": 3_000,
        "advance_cents": 2_500,
    }
    terms.update(overrides)
    licence = rights.add_licence(conn, ACTOR, **terms)  # type: ignore[arg-type]
    return int(licence["id"])


def test_licensor_and_licence_validation(conn: sqlite3.Connection) -> None:
    make_run(conn)
    licence_id = make_licence(conn)
    with pytest.raises(ConflictError):
        rights.add_licensor(conn, ACTOR, code="estate", name="Again")
    with pytest.raises(ValidationError):
        rights.add_licence(
            conn,
            ACTOR,
            production_code="HAMLET",
            licensor_code="ESTATE",
            kind="play",
            starts_on="2026-09-01",
            ends_on="2026-08-01",
            royalty_bp=1000,
        )
    with pytest.raises(ValidationError):
        rights.add_licence(
            conn,
            ACTOR,
            production_code="HAMLET",
            licensor_code="ESTATE",
            kind="music",
            starts_on="2026-09-01",
            ends_on="2026-12-31",
        )
    with pytest.raises(NotFoundError):
        rights.get_licensor(conn, "nobody")
    with pytest.raises(NotFoundError):
        rights.get_licence(conn, 999)
    licence = rights.get_licence(conn, licence_id)
    assert licence["status"] == "draft"
    assert licence["performances_used"] == 2
    assert licence["advance_remaining_cents"] == 2_500


def test_exclusive_overlap_and_transitions(conn: sqlite3.Connection) -> None:
    make_run(conn)
    first = make_licence(conn)
    rights.set_licence_status(conn, ACTOR, first, "active")
    second = rights.add_licence(
        conn,
        ACTOR,
        production_code="HAMLET",
        licensor_code="ESTATE",
        kind="play",
        starts_on="2026-10-01",
        ends_on="2027-03-31",
        royalty_bp=800,
    )
    with pytest.raises(ConflictError):
        rights.set_licence_status(conn, ACTOR, int(second["id"]), "active")
    # A non-exclusive licence for the same right may overlap.
    shared = rights.add_licence(
        conn,
        ACTOR,
        production_code="HAMLET",
        licensor_code="ESTATE",
        kind="play",
        starts_on="2026-10-01",
        ends_on="2027-03-31",
        royalty_bp=200,
        exclusive=False,
    )
    rights.set_licence_status(conn, ACTOR, int(shared["id"]), "active")
    # A different right may overlap exclusively.
    music = rights.add_licence(
        conn,
        ACTOR,
        production_code="HAMLET",
        licensor_code="ESTATE",
        kind="music",
        starts_on="2026-10-01",
        ends_on="2027-03-31",
        royalty_bp=300,
    )
    rights.set_licence_status(conn, ACTOR, int(music["id"]), "active")
    with pytest.raises(StateError):
        rights.set_licence_status(conn, ACTOR, first, "draft")
    rights.set_licence_status(conn, ACTOR, first, "expired")
    with pytest.raises(StateError):
        rights.set_licence_status(conn, ACTOR, first, "active")


def test_statement_maths_recoupment_and_payments(conn: sqlite3.Connection) -> None:
    perf1, perf2 = make_run(conn)
    assert rights.performance_gross_cents(conn, perf1) == 20_000
    assert rights.performance_gross_cents(conn, perf2) == 5_000
    licence_id = make_licence(conn)
    with pytest.raises(StateError):
        rights.generate_statement(
            conn, ACTOR, licence_id, period_start="2026-10-01", period_end="2026-10-31"
        )
    rights.set_licence_status(conn, ACTOR, licence_id, "active")
    statement = rights.generate_statement(
        conn, ACTOR, licence_id, period_start="2026-10-01", period_end="2026-10-31"
    )
    # 10% of $200 = $20 and 10% of $50 = $5; the $30 minimum wins both.
    assert statement["performances_count"] == 2
    assert statement["gross_cents"] == 25_000
    assert statement["royalty_cents"] == 6_000
    assert statement["minimum_applied_count"] == 2
    assert statement["advance_recouped_cents"] == 2_500
    assert statement["amount_due_cents"] == 3_500
    assert [line["royalty_cents"] for line in statement["lines"]] == [3_000, 3_000]
    with pytest.raises(ConflictError):
        rights.generate_statement(
            conn, ACTOR, licence_id, period_start="2026-10-15", period_end="2026-11-15"
        )
    statement_id = int(statement["id"])
    with pytest.raises(StateError):
        rights.record_payment(conn, ACTOR, statement_id, amount_cents=100, paid_on="2026-11-05")
    issued = rights.issue_statement(conn, ACTOR, statement_id, issued_on="2026-11-01")
    assert issued["due_on"] == "2026-12-01"
    with pytest.raises(StateError):
        rights.issue_statement(conn, ACTOR, statement_id, issued_on="2026-11-02")
    with pytest.raises(ConflictError):
        rights.record_payment(conn, ACTOR, statement_id, amount_cents=3_501, paid_on="2026-11-05")
    partial = rights.record_payment(
        conn,
        ACTOR,
        statement_id,
        amount_cents=2_000,
        paid_on="2026-11-05",
        reference="TRX-1",
    )
    assert partial["status"] == "issued"
    assert partial["balance_cents"] == 1_500
    with pytest.raises(StateError):
        rights.void_statement(conn, ACTOR, statement_id)
    settled = rights.record_payment(
        conn, ACTOR, statement_id, amount_cents=1_500, paid_on="2026-11-20"
    )
    assert settled["status"] == "paid"
    assert settled["balance_cents"] == 0
    licence = rights.get_licence(conn, licence_id)
    assert licence["advance_remaining_cents"] == 0
    assert licence["outstanding_cents"] == 0
    assert licence["paid_cents"] == 3_500


def test_rate_beats_minimum_and_void_releases(conn: sqlite3.Connection) -> None:
    make_run(conn)
    licence_id = make_licence(
        conn, royalty_bp=2000, minimum_per_performance_cents=1_000, advance_cents=0
    )
    rights.set_licence_status(conn, ACTOR, licence_id, "active")
    statement = rights.generate_statement(
        conn, ACTOR, licence_id, period_start="2026-10-01", period_end="2026-10-01"
    )
    # 20% of $200 = $40, above the $10 minimum.
    assert statement["royalty_cents"] == 4_000
    assert statement["minimum_applied_count"] == 0
    assert statement["amount_due_cents"] == 4_000
    rights.void_statement(conn, ACTOR, int(statement["id"]))
    # The voided period is free again.
    again = rights.generate_statement(
        conn, ACTOR, licence_id, period_start="2026-10-01", period_end="2026-10-31"
    )
    assert again["performances_count"] == 2
    assert again["royalty_cents"] == 4_000 + 1_000


def test_cap_warning_and_report(conn: sqlite3.Connection) -> None:
    make_run(conn)
    licence_id = make_licence(conn, max_performances=1)
    rights.set_licence_status(conn, ACTOR, licence_id, "active")
    licence = rights.get_licence(conn, licence_id)
    assert licence["cap_exceeded"] is True
    assert licence["performances_remaining"] == 0
    report = rights.production_royalty_report(conn, "HAMLET")
    assert report["totals"]["licences"] == 1
    assert len(report["warnings"]) == 1
    assert "over its cap" in report["warnings"][0]
    listed = rights.list_licences(conn, production_code="HAMLET", status="active")
    assert len(listed) == 1
    assert rights.list_statements(conn, licence_id=licence_id) == []


def test_terminate_with_outstanding_refused(conn: sqlite3.Connection) -> None:
    make_run(conn)
    licence_id = make_licence(conn, advance_cents=0)
    rights.set_licence_status(conn, ACTOR, licence_id, "active")
    statement = rights.generate_statement(
        conn, ACTOR, licence_id, period_start="2026-10-01", period_end="2026-10-31"
    )
    rights.issue_statement(conn, ACTOR, int(statement["id"]), issued_on="2026-11-01")
    with pytest.raises(StateError):
        rights.set_licence_status(conn, ACTOR, licence_id, "terminated")
    rights.record_payment(
        conn,
        ACTOR,
        int(statement["id"]),
        amount_cents=int(statement["amount_due_cents"]),
        paid_on="2026-11-10",
    )
    terminated = rights.set_licence_status(conn, ACTOR, licence_id, "terminated")
    assert terminated["status"] == "terminated"


def test_rights_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("rights", "licensor-add", "estate", "The Estate") == 0
    assert run("rights", "licensors") == 0
    assert (
        run(
            "rights",
            "licence-add",
            "hamlet",
            "estate",
            "play",
            "2026-09-01",
            "2026-12-31",
            "--royalty-percent",
            "10",
            "--minimum",
            "30",
            "--advance",
            "25",
        )
        == 0
    )
    assert run("rights", "licence-status", "1", "active") == 0
    assert run("rights", "licences", "--production", "hamlet") == 0
    assert run("rights", "statement", "1", "2026-10-01", "2026-10-31") == 0
    out = capsys.readouterr().out
    assert "Performances" in out
    assert run("rights", "issue", "1", "2026-11-01") == 0
    assert run("rights", "report", "hamlet") == 0
    assert run("rights", "licence-show", "99") == 1
    assert run("rights", "pay", "1", "not-money", "2026-11-05") == 2
