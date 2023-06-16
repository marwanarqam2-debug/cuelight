"""Patron services: SLA clocks, lifecycle, sweep, compensation, reports."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import patron, people
from cuelight.db import SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house

OPENED = "2026-10-02T09:00"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    people.add_person(
        conn,
        ACTOR,
        code="fay",
        name="Fay Front",
        email="fay@example.com",
        disciplines=("front_of_house",),
    )
    people.add_person(
        conn,
        ACTOR,
        code="gus",
        name="Gus Guest",
        email="gus@example.com",
        disciplines=("front_of_house",),
    )
    return conn


def open_case(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "kind": "complaint",
        "category": "seating",
        "channel": "email",
        "patron_name": "Nadia Patron",
        "patron_email": "nadia@example.com",
        "subject": "Blocked view",
        "opened_at": OPENED,
    }
    values.update(overrides)
    return patron.add_case(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_case_opening_sets_sla_clocks(house: sqlite3.Connection) -> None:
    case = open_case(house)
    assert case["reference"] == "PS-0001"
    assert case["status"] == "open"
    assert case["first_response_due"] == "2026-10-05T09:00"  # normal: 72h
    assert case["resolution_due"] == "2026-10-16T09:00"  # normal: 336h
    critical = open_case(
        house,
        patron_email="other@example.com",
        severity="critical",
        kind="incident",
        category="facilities",
    )
    assert critical["first_response_due"] == "2026-10-02T13:00"  # 4h
    assert critical["resolution_due"] == "2026-10-04T09:00"  # 48h
    fetched = patron.get_case(house, "ps-0001")
    assert fetched["id"] == case["id"]
    with pytest.raises(NotFoundError):
        patron.get_case(house, "PS-9999")


def test_opening_validation(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # compliment cannot be critical
        open_case(house, kind="compliment", severity="critical")
    with pytest.raises(ValidationError):  # incident cannot be low
        open_case(house, kind="incident", severity="low")
    with pytest.raises(ValidationError):  # unknown category
        open_case(house, category="weather")
    with pytest.raises(ValidationError):  # bad email
        open_case(house, patron_email="not-an-email")
    with pytest.raises(NotFoundError):  # unknown performance
        open_case(house, performance_id=999)


def test_duplicate_detection(house: sqlite3.Connection) -> None:
    perf = add_performance(house)
    first = open_case(house, performance_id=perf)
    assert first["production_code"] == "HAMLET"
    with pytest.raises(ConflictError):
        open_case(house, performance_id=perf, subject="Same again")
    # A different category is a different case; insisting also works.
    open_case(house, performance_id=perf, category="staff")
    forced = open_case(house, performance_id=perf, allow_duplicate=True)
    assert forced["reference"] != first["reference"]
    # Once resolved, the same patron may raise the same issue again.
    patron.resolve_case(
        house, ACTOR, int(first["id"]), at="2026-10-03T09:00", summary="Moved seats"
    )
    patron.resolve_case(
        house, ACTOR, int(forced["id"]), at="2026-10-03T10:00", summary="Duplicate merged"
    )
    again = open_case(house, performance_id=perf)
    assert again["status"] == "open"


def test_lifecycle_and_first_response(house: sqlite3.Connection) -> None:
    case = open_case(house)
    case_id = int(case["id"])
    noted = patron.add_event(
        house,
        ACTOR,
        case_id,
        kind="note",
        body="Checking seat map",
        at="2026-10-02T10:00",
    )
    assert noted["first_responded_at"] is None  # notes do not answer the patron
    acked = patron.acknowledge_case(house, ACTOR, case_id, at="2026-10-02T11:00")
    assert acked["status"] == "acknowledged"
    assert acked["first_responded_at"] == "2026-10-02T11:00"
    assert acked["first_response_met"] is True
    with pytest.raises(StateError):  # cannot acknowledge twice
        patron.acknowledge_case(house, ACTOR, case_id, at="2026-10-02T12:00")
    started = patron.start_case(house, ACTOR, case_id, at="2026-10-02T13:00")
    assert started["status"] == "in_progress"
    responded = patron.add_event(
        house,
        ACTOR,
        case_id,
        kind="response",
        body="We are sorry",
        at="2026-10-02T14:00",
    )
    assert responded["first_responded_at"] == "2026-10-02T11:00"  # first stamp wins
    events = patron.list_events(house, case_id)
    assert [e["kind"] for e in events] == [
        "status",
        "note",
        "status",
        "status",
        "response",
    ]


def test_assignment_rules(house: sqlite3.Connection) -> None:
    case = open_case(house)
    case_id = int(case["id"])
    assigned = patron.assign_case(house, ACTOR, case_id, person_code="fay", at="2026-10-02T10:00")
    assert assigned["assignee_code"] == "FAY"
    people.set_person_status(house, ACTOR, "GUS", "inactive")
    with pytest.raises(StateError):
        patron.assign_case(house, ACTOR, case_id, person_code="gus", at="2026-10-02T11:00")
    with pytest.raises(ValidationError):  # before opening
        patron.assign_case(house, ACTOR, case_id, person_code="fay", at="2026-10-01T10:00")
    listed = patron.list_cases(house, assignee_code="FAY", open_only=True)
    assert [c["reference"] for c in listed] == [case["reference"]]


def test_resolve_compensation_and_close(house: sqlite3.Connection) -> None:
    case = open_case(house)
    case_id = int(case["id"])
    with pytest.raises(ValidationError):  # kind without amount
        patron.resolve_case(
            house,
            ACTOR,
            case_id,
            at="2026-10-03T09:00",
            summary="Sorry",
            compensation_kind="voucher",
            compensation_cents=0,
        )
    with pytest.raises(ValidationError):  # amount without kind
        patron.resolve_case(
            house,
            ACTOR,
            case_id,
            at="2026-10-03T09:00",
            summary="Sorry",
            compensation_cents=2_500,
        )
    resolved = patron.resolve_case(
        house,
        ACTOR,
        case_id,
        at="2026-10-03T09:00",
        summary="Reseated and voucher issued",
        compensation_kind="voucher",
        compensation_cents=2_500,
    )
    assert resolved["status"] == "resolved"
    assert resolved["resolution_met"] is True
    assert resolved["first_responded_at"] == "2026-10-03T09:00"
    with pytest.raises(ValidationError):  # satisfaction out of range
        patron.close_case(house, ACTOR, case_id, at="2026-10-04T09:00", satisfaction_score=6)
    closed = patron.close_case(house, ACTOR, case_id, at="2026-10-04T09:00", satisfaction_score=4)
    assert closed["status"] == "closed"
    assert closed["satisfaction_score"] == 4
    with pytest.raises(StateError):  # closed cases take no events
        patron.add_event(house, ACTOR, case_id, kind="note", body="late", at="2026-10-05T09:00")


def test_compliment_is_not_compensated(house: sqlite3.Connection) -> None:
    case = open_case(house, kind="compliment", category="performance", severity="low")
    with pytest.raises(ValidationError):
        patron.resolve_case(
            house,
            ACTOR,
            int(case["id"]),
            at="2026-10-03T09:00",
            summary="Thanks passed on",
            compensation_kind="gift",
            compensation_cents=1_000,
        )
    resolved = patron.resolve_case(
        house,
        ACTOR,
        int(case["id"]),
        at="2026-10-03T09:00",
        summary="Thanks passed to the company",
    )
    assert resolved["compensation_cents"] == 0


def test_escalation_tightens_clocks(house: sqlite3.Connection) -> None:
    case = open_case(house)  # normal
    escalated = patron.escalate_case(
        house, ACTOR, int(case["id"]), at="2026-10-03T09:00", reason="Press copied in"
    )
    assert escalated["severity"] == "high"
    assert escalated["first_response_due"] == "2026-10-03T09:00"  # opened + 24h
    assert escalated["resolution_due"] == "2026-10-07T09:00"  # opened + 120h
    patron.escalate_case(house, ACTOR, int(case["id"]), at="2026-10-03T10:00")
    with pytest.raises(StateError):  # already critical
        patron.escalate_case(house, ACTOR, int(case["id"]), at="2026-10-03T11:00")


def test_sweep_escalates_breaches_once(house: sqlite3.Connection) -> None:
    breached = open_case(house, severity="high")  # first response due +24h
    fresh = open_case(house, patron_email="fresh@example.com", opened_at="2026-10-03T08:00")
    critical = open_case(
        house,
        patron_email="crit@example.com",
        kind="incident",
        category="facilities",
        severity="critical",
    )
    report = patron.sweep_breaches(house, ACTOR, now="2026-10-03T12:00")
    assert report["breached"] == 2
    assert report["escalated"] == [breached["reference"]]
    assert report["already_critical"] == [critical["reference"]]
    assert patron.get_case(house, breached["reference"])["severity"] == "critical"
    assert patron.get_case(house, fresh["reference"])["severity"] == "normal"
    # Re-running at the same moment escalates nothing further.
    again = patron.sweep_breaches(house, ACTOR, now="2026-10-03T12:00")
    assert again["escalated"] == []


def test_reopen_window(house: sqlite3.Connection) -> None:
    case = open_case(house)
    case_id = int(case["id"])
    patron.resolve_case(
        house,
        ACTOR,
        case_id,
        at="2026-10-03T09:00",
        summary="Fixed",
        compensation_kind="refund",
        compensation_cents=5_000,
    )
    reopened = patron.reopen_case(
        house, ACTOR, case_id, at="2026-10-10T09:00", reason="Refund never arrived"
    )
    assert reopened["status"] == "in_progress"
    assert reopened["reopened_count"] == 1
    assert reopened["compensation_cents"] == 0  # decision reset
    assert reopened["resolution_due"] == "2026-10-24T09:00"  # reopen + 336h
    patron.resolve_case(house, ACTOR, case_id, at="2026-10-11T09:00", summary="Paid")
    with pytest.raises(StateError):  # more than thirty days later
        patron.reopen_case(house, ACTOR, case_id, at="2026-11-20T09:00", reason="Still unhappy")


def test_reports(house: sqlite3.Connection) -> None:
    perf = add_performance(house)
    first = open_case(house, performance_id=perf)
    second = open_case(
        house,
        patron_email="two@example.com",
        category="box_office",
        severity="high",
        performance_id=perf,
    )
    open_case(
        house, patron_email="three@example.com", kind="enquiry", category="pricing", severity="low"
    )
    patron.assign_case(house, ACTOR, int(first["id"]), person_code="fay", at="2026-10-02T10:00")
    patron.assign_case(house, ACTOR, int(second["id"]), person_code="fay", at="2026-10-02T10:05")
    patron.acknowledge_case(house, ACTOR, int(first["id"]), at="2026-10-02T12:00")
    patron.resolve_case(
        house,
        ACTOR,
        int(first["id"]),
        at="2026-10-03T09:00",
        summary="Done",
        compensation_kind="credit",
        compensation_cents=1_500,
    )
    patron.close_case(house, ACTOR, int(first["id"]), at="2026-10-03T10:00", satisfaction_score=5)

    summary = patron.summary_report(house, since="2026-10-01T00:00", until="2026-10-31T23:59")
    assert summary["cases"] == 3
    assert summary["by_kind"] == {"complaint": 2, "enquiry": 1}
    assert summary["first_response_met_pct"] == 100.0
    assert summary["resolution_met_pct"] == 100.0
    assert summary["avg_resolution_hours"] == 24.0
    assert summary["compensation_cents"] == 1_500
    assert summary["avg_satisfaction"] == 5.0

    ageing = patron.ageing_report(house, now="2026-10-06T09:00")
    assert ageing["open_cases"] == 2
    assert ageing["buckets"]["3_to_7d"] == 2
    assert ageing["unassigned"] == 1
    assert ageing["breached_first_response"] == [second["reference"]]

    workload = patron.workload_report(house)
    assert workload[0]["assignee_code"] == "FAY"
    assert workload[0]["open_cases"] == 1
    assert workload[0]["urgent_open"] == 1
    assert workload[0]["finished_cases"] == 1

    production = patron.production_report(house, "HAMLET")
    assert production["cases"] == 2
    assert production["open_cases"] == 1
    assert production["compensation_cents"] == 1_500
    with pytest.raises(NotFoundError):
        patron.production_report(house, "MACBETH")


def test_list_ordering_and_filters(house: sqlite3.Connection) -> None:
    low = open_case(house, severity="low")
    high = open_case(house, patron_email="hi@example.com", severity="high", category="staff")
    rows = patron.list_cases(house, open_only=True)
    assert [r["reference"] for r in rows] == [high["reference"], low["reference"]]
    assert [r["reference"] for r in patron.list_cases(house, severity="low")] == [low["reference"]]


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("init") == 0
    assert (
        run(
            "person",
            "add",
            "fay",
            "Fay Front",
            "fay@example.com",
        )
        == 0
    )
    assert (
        run(
            "patron",
            "case-add",
            "complaint",
            "seating",
            "email",
            "Nadia Patron",
            "nadia@example.com",
            "Blocked view",
            OPENED,
            "--severity",
            "high",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "PS-0001" in out
    assert run("patron", "case-assign", "PS-0001", "FAY", "2026-10-02T10:00") == 0
    assert run("patron", "case-ack", "PS-0001", "2026-10-02T11:00") == 0
    assert (
        run(
            "patron",
            "case-respond",
            "PS-0001",
            "Sorry about the pillar",
            "2026-10-02T12:00",
        )
        == 0
    )
    assert (
        run(
            "patron",
            "case-resolve",
            "PS-0001",
            "2026-10-03T09:00",
            "--summary",
            "Voucher sent",
            "--compensation-kind",
            "voucher",
            "--compensation",
            "25.00",
        )
        == 0
    )
    assert run("patron", "case-close", "PS-0001", "2026-10-03T10:00", "--satisfaction", "4") == 0
    assert run("patron", "case-show", "PS-0001") == 0
    assert "closed" in capsys.readouterr().out
    assert run("patron", "case-list", "--open-only") == 0
    assert run("patron", "sweep", "2026-10-04T09:00") == 0
    assert run("patron", "report", "2026-10-01T00:00", "2026-10-31T23:59") == 0
    assert run("patron", "ageing", "2026-10-04T09:00") == 0
    assert run("patron", "workload") == 0


def test_schema_version(house: sqlite3.Connection) -> None:
    assert current_version(house) == SCHEMA_VERSION >= 40
