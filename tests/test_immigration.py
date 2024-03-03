"""Immigration: sponsorship allocation, fee gates, cover, appeals."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import immigration, people, productions
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

OTHER = "Priya Front"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet")
    people.add_person(
        conn,
        ACTOR,
        code="ana",
        name="Ana Actor",
        email="ana@example.com",
        disciplines=("actor",),
    )
    people.add_person(
        conn,
        ACTOR,
        code="ben",
        name="Ben Actor",
        email="ben@example.com",
        disciplines=("actor",),
    )
    immigration.create_licence(
        conn,
        ACTOR,
        code="lic1",
        holder_name="Grand Theatre",
        authorising_officer="House Manager",
    )
    immigration.set_licence_status(
        conn,
        ACTOR,
        "LIC1",
        "active",
        on="2026-01-05",
        licence_number="SPONSOR-1",
        issued_on="2026-01-01",
        expires_on="2030-01-01",
        rating="A",
        allocation_total=2,
    )
    return conn


def application(conn: sqlite3.Connection, code: str = "visa1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "person_code": "ANA",
        "route": "creative_worker",
        "engagement_starts_on": "2026-09-01",
        "engagement_ends_on": "2026-12-31",
        "production_code": "HAMLET",
        "licence_code": "LIC1",
        "job_title": "Principal actor",
        "passport_country": "Brazil",
        "passport_expires_on": "2028-01-01",
    }
    values.update(overrides)
    return immigration.create_application(conn, ACTOR, **values)  # type: ignore[arg-type]


def ready(conn: sqlite3.Connection, code: str = "visa1", **overrides: object) -> dict:
    """An application with certificate assigned and quoted fees paid."""
    application(conn, code, **overrides)
    immigration.assign_certificate(
        conn,
        ACTOR,
        code.upper(),
        code=f"cos-{code}",
        reference=f"REF-{code.upper()}",
        assigned_on="2026-06-01",
    )
    for fee in immigration.charge_quoted_fees(conn, ACTOR, code.upper(), due_on="2026-06-02"):
        immigration.advance_fee(conn, ACTOR, str(fee["code"]), outcome="paid", on="2026-06-03")
    return immigration.get_application(conn, code.upper())


def granted(conn: sqlite3.Connection, code: str = "visa1", **overrides: object) -> dict:
    ready(conn, code, **overrides)
    immigration.submit_application(conn, ACTOR, code.upper(), on="2026-06-10")
    return immigration.decide_application(
        conn,
        ACTOR,
        code.upper(),
        outcome="granted",
        on="2026-07-01",
        valid_from="2026-08-15",
        valid_until="2027-01-31",
    )


def test_surcharge_arithmetic() -> None:
    assert immigration.health_surcharge_cents(1) == 51_750
    assert immigration.health_surcharge_cents(183) == 51_750
    assert immigration.health_surcharge_cents(184) == 103_500
    assert immigration.health_surcharge_cents(366) == 103_500
    assert immigration.health_surcharge_cents(367) == 155_250


def test_licence_lifecycle(house: sqlite3.Connection) -> None:
    licence = immigration.get_licence(house, "LIC1")
    assert licence["allocation_left"] == 2
    with pytest.raises(ConflictError):
        immigration.create_licence(house, ACTOR, code="LIC1", holder_name="Again")
    with pytest.raises(ConflictError):
        immigration.create_licence(
            house,
            ACTOR,
            code="lic2",
            holder_name="Other",
            licence_number="SPONSOR-1",
        )
    immigration.create_licence(house, ACTOR, code="lic2", holder_name="Other")
    with pytest.raises(ValidationError):  # activation needs number and dates
        immigration.set_licence_status(house, ACTOR, "LIC2", "active", on="2026-01-05")
    with pytest.raises(StateError):
        immigration.set_licence_status(house, ACTOR, "LIC1", "applied", on="2026-01-06")
    with pytest.raises(ValidationError):  # suspension needs a note
        immigration.set_licence_status(house, ACTOR, "LIC1", "suspended", on="2026-02-01")
    immigration.set_licence_status(house, ACTOR, "LIC1", "suspended", on="2026-02-01", note="Audit")
    immigration.set_licence_status(house, ACTOR, "LIC1", "active", on="2026-02-15")
    immigration.set_licence_allocation(house, ACTOR, "LIC1", allocation_total=5, on="2026-02-16")
    assert immigration.get_licence(house, "LIC1")["allocation_total"] == 5
    assert len(immigration.list_licences(house, status="active")) == 1
    with pytest.raises(NotFoundError):
        immigration.get_licence(house, "NOPE")


def test_application_validation_and_overlap(house: sqlite3.Connection) -> None:
    made = application(house)
    assert made["status"] == "draft"
    with pytest.raises(ConflictError):  # overlapping live case for Ana
        application(house, "visa2")
    application(house, "visa2", engagement_starts_on="2027-03-01", engagement_ends_on="2027-05-31")
    with pytest.raises(ValidationError):  # sponsored route needs a licence
        application(house, "visa3", person_code="BEN", licence_code=None)
    with pytest.raises(ValidationError):  # end before start
        application(house, "visa3", person_code="BEN", engagement_ends_on="2026-08-01")
    assert len(immigration.list_applications(house, person_code="ANA")) == 2
    assert len(immigration.list_applications(house, route="creative_worker")) == 2
    assert len(immigration.list_applications(house, production_code="HAMLET")) == 2


def test_certificate_allocation(house: sqlite3.Connection) -> None:
    application(house)
    application(house, "visa2", person_code="BEN")
    certificate = immigration.assign_certificate(
        house, ACTOR, "VISA1", code="cos1", reference="REF-1", assigned_on="2026-06-01"
    )
    assert certificate["valid_until"] == "2026-08-30"
    assert immigration.get_licence(house, "LIC1")["allocation_left"] == 1
    with pytest.raises(ConflictError):  # already holds one
        immigration.assign_certificate(
            house,
            ACTOR,
            "VISA1",
            code="cos2",
            reference="REF-2",
            assigned_on="2026-06-01",
        )
    immigration.assign_certificate(
        house, ACTOR, "VISA2", code="cos2", reference="REF-2", assigned_on="2026-06-01"
    )
    assert immigration.get_licence(house, "LIC1")["allocation_left"] == 0
    # Withdrawing returns allocation; expiry does not.
    immigration.withdraw_certificate(house, ACTOR, "COS1", on="2026-06-05", note="Cast change")
    assert immigration.get_licence(house, "LIC1")["allocation_left"] == 1
    assert immigration.get_application(house, "VISA1")["certificate_code"] is None
    expired = immigration.expire_certificates(house, ACTOR, on="2026-09-01")
    assert [c["code"] for c in expired] == ["COS2"]
    assert immigration.get_licence(house, "LIC1")["allocation_left"] == 1
    with pytest.raises(ValidationError):  # allocation below usage
        immigration.set_licence_allocation(
            house, ACTOR, "LIC1", allocation_total=0, on="2026-09-02"
        )
    assert len(immigration.list_certificates(house, licence_code="LIC1")) == 2


def test_dependants_and_fee_quote(house: sqlite3.Connection) -> None:
    application(house)
    immigration.add_dependant(
        house,
        ACTOR,
        "VISA1",
        full_name="Sam Spouse",
        relation="spouse",
        date_of_birth="1990-01-01",
    )
    child = immigration.add_dependant(
        house,
        ACTOR,
        "VISA1",
        full_name="Kit Child",
        relation="child",
        date_of_birth="2018-01-01",
    )
    with pytest.raises(ValidationError):  # adult child dependant
        immigration.add_dependant(
            house,
            ACTOR,
            "VISA1",
            full_name="Old Child",
            relation="child",
            date_of_birth="2000-01-01",
        )
    quote = immigration.quote_fees(house, "VISA1")
    # 122 engagement days -> one surcharge block each, three people.
    assert quote["validity_days"] == 122
    lines = {line["kind"]: line["amount_cents"] for line in quote["lines"]}
    assert lines["application_fee"] == 29_800
    assert lines["health_surcharge"] == 51_750
    assert lines["dependant_fee"] == 59_600
    assert lines["dependant_surcharge"] == 103_500
    assert quote["total_cents"] == 244_650
    immigration.withdraw_dependant(house, ACTOR, int(child["id"]), on="2026-06-01")
    assert immigration.quote_fees(house, "VISA1")["dependants"] == 1
    assert len(immigration.list_dependants(house, "VISA1")) == 2


def test_submission_gates(house: sqlite3.Connection) -> None:
    application(house)
    answer = immigration.check_submission(house, "VISA1", on="2026-06-10")
    assert not answer["ready"]
    assert any("certificate" in r for r in answer["reasons"])
    assert any("fee" in r for r in answer["reasons"])
    with pytest.raises(StateError):
        immigration.submit_application(house, ACTOR, "VISA1", on="2026-06-10")
    ready(house, "visa2", person_code="BEN")
    assert immigration.check_submission(house, "VISA2", on="2026-06-10")["ready"]
    submitted = immigration.submit_application(house, ACTOR, "VISA2", on="2026-06-10")
    assert submitted["status"] == "submitted"
    assert submitted["certificate_status"] == "used"
    with pytest.raises(StateError):
        immigration.submit_application(house, ACTOR, "VISA2", on="2026-06-11")


def test_submission_salary_and_passport_gates(house: sqlite3.Connection) -> None:
    application(
        house,
        route="skilled_worker",
        salary_cents=3_000_000,
        passport_expires_on="2027-01-01",
    )
    immigration.assign_certificate(
        house, ACTOR, "VISA1", code="cos1", reference="REF-1", assigned_on="2026-06-01"
    )
    for fee in immigration.charge_quoted_fees(house, ACTOR, "VISA1", due_on="2026-06-02"):
        immigration.advance_fee(house, ACTOR, str(fee["code"]), outcome="paid", on="2026-06-03")
    reasons = immigration.check_submission(house, "VISA1", on="2026-06-10")["reasons"]
    assert any("salary" in r for r in reasons)
    assert any("passport" in r for r in reasons)


def test_grant_cover_and_arrival(house: sqlite3.Connection) -> None:
    made = granted(house)
    assert made["status"] == "granted"
    assert made["coverage_gaps"] == []
    # No right-to-work check yet: not covered.
    answer = immigration.cover_check(house, "ANA", starts_on="2026-09-01", ends_on="2026-12-31")
    assert not answer["covered"]
    check = immigration.record_check(
        house,
        ACTOR,
        "ANA",
        kind="online_share_code",
        outcome="clear",
        checked_on="2026-08-20",
        permission_until="2027-01-31",
        application_code="VISA1",
    )
    assert check["follow_up_on"] == "2027-01-01"
    answer = immigration.cover_check(house, "ANA", starts_on="2026-09-01", ends_on="2026-12-31")
    assert answer["covered"] and answer["application_code"] == "VISA1"
    # A window starting before the check is not covered.
    assert not immigration.cover_check(house, "ANA", starts_on="2026-08-15", ends_on="2026-12-31")[
        "covered"
    ]
    arrived = immigration.record_arrival(house, ACTOR, "VISA1", entered_on="2026-08-25")
    assert arrived["entered_on"] == "2026-08-25"
    with pytest.raises(ValidationError):
        immigration.record_arrival(house, ACTOR, "VISA1", entered_on="2026-08-01")
    assert len(immigration.list_checks(house, "ANA", outcome="clear")) == 1


def test_grant_with_coverage_gap(house: sqlite3.Connection) -> None:
    ready(house)
    immigration.submit_application(house, ACTOR, "VISA1", on="2026-06-10")
    made = immigration.decide_application(
        house,
        ACTOR,
        "VISA1",
        outcome="granted",
        on="2026-07-01",
        valid_from="2026-09-15",
        valid_until="2026-12-15",
    )
    assert len(made["coverage_gaps"]) == 2


def test_refusal_appeal_and_refunds(house: sqlite3.Connection) -> None:
    ready(house)
    immigration.submit_application(house, ACTOR, "VISA1", on="2026-06-10")
    immigration.record_biometrics(house, ACTOR, "VISA1", on="2026-06-12")
    with pytest.raises(ValidationError):  # refusal needs reasons
        immigration.decide_application(house, ACTOR, "VISA1", outcome="refused", on="2026-07-01")
    refused = immigration.decide_application(
        house,
        ACTOR,
        "VISA1",
        outcome="refused",
        on="2026-07-01",
        refusal_reasons="Insufficient evidence",
    )
    assert refused["appeal_by_on"] == "2026-07-29"  # 28 days, out of country
    fees = {f["kind"]: f for f in immigration.list_fees(house, "VISA1")}
    assert fees["health_surcharge"]["status"] == "refund_pending"
    assert fees["application_fee"]["status"] == "paid"
    with pytest.raises(StateError):  # appeal too late
        immigration.lodge_appeal(house, ACTOR, "VISA1", on="2026-07-30", grounds="Error")
    immigration.lodge_appeal(
        house, ACTOR, "VISA1", on="2026-07-20", grounds="Evidence was supplied"
    )
    allowed = immigration.decide_appeal(house, ACTOR, "VISA1", outcome="allowed", on="2026-08-01")
    assert allowed["status"] == "submitted"
    fees = {f["kind"]: f for f in immigration.list_fees(house, "VISA1")}
    assert fees["health_surcharge"]["status"] == "paid"  # refund cancelled
    made = immigration.decide_application(
        house,
        ACTOR,
        "VISA1",
        outcome="granted",
        on="2026-08-10",
        valid_from="2026-08-15",
        valid_until="2027-01-31",
    )
    assert made["status"] == "granted"


def test_fee_lifecycle(house: sqlite3.Connection) -> None:
    application(house)
    fee = immigration.record_fee(
        house,
        ACTOR,
        "VISA1",
        code="fee1",
        kind="priority",
        amount_cents=50_000,
        due_on="2026-06-02",
    )
    with pytest.raises(StateError):  # cannot refund a due fee
        immigration.advance_fee(house, ACTOR, "FEE1", outcome="refunded", on="2026-06-03")
    with pytest.raises(ValidationError):  # waiving needs a note
        immigration.advance_fee(house, ACTOR, "FEE1", outcome="waived", on="2026-06-03")
    immigration.advance_fee(
        house, ACTOR, "FEE1", outcome="waived", on="2026-06-03", note="Hardship"
    )
    assert immigration.get_application(house, "VISA1")["fees_waived_cents"] == 50_000
    charged = immigration.charge_quoted_fees(house, ACTOR, "VISA1", due_on="2026-06-02")
    assert len(charged) == 2
    assert immigration.charge_quoted_fees(house, ACTOR, "VISA1", due_on="2026-06-02") == []
    assert fee["status"] == "due"


def test_withdraw_and_curtail_and_expire(house: sqlite3.Connection) -> None:
    ready(house)
    withdrawn = immigration.withdraw_application(
        house, ACTOR, "VISA1", on="2026-06-15", note="Role recast"
    )
    assert withdrawn["status"] == "withdrawn"
    assert withdrawn["fees_refund_pending_cents"] == 51_750
    # Certificate was assigned, not used: allocation returns.
    assert immigration.get_licence(house, "LIC1")["allocation_left"] == 2

    made = granted(house, "visa2", person_code="BEN")
    assert made["status"] == "granted"
    with pytest.raises(ValidationError):  # curtailment must shorten
        immigration.curtail_application(
            house,
            ACTOR,
            "VISA2",
            on="2026-11-01",
            new_valid_until="2027-02-28",
            reason="Early finish",
        )
    curtailed = immigration.curtail_application(
        house,
        ACTOR,
        "VISA2",
        on="2026-11-01",
        new_valid_until="2026-11-30",
        reason="Engagement ended early",
    )
    assert curtailed["status"] == "curtailed"
    expired = immigration.expire_applications(house, ACTOR, on="2026-12-01")
    assert [a["code"] for a in expired] == ["VISA2"]


def test_right_to_work_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # clear needs permission end
        immigration.record_check(
            house,
            ACTOR,
            "ANA",
            kind="manual_document",
            outcome="clear",
            checked_on="2026-08-20",
        )
    failed = immigration.record_check(
        house,
        ACTOR,
        "ANA",
        kind="manual_document",
        outcome="failed",
        checked_on="2026-08-20",
    )
    assert failed["outcome"] == "failed"
    with pytest.raises(ValidationError):  # application of another person
        application(house, person_code="BEN")
        immigration.record_check(
            house,
            ACTOR,
            "ANA",
            kind="online_share_code",
            outcome="clear",
            checked_on="2026-08-21",
            permission_until="2027-01-31",
            application_code="VISA1",
        )


def test_sponsor_events(house: sqlite3.Connection) -> None:
    granted(house)
    event = immigration.record_event(
        house,
        ACTOR,
        kind="arrival",
        occurred_on="2026-08-25",
        application_code="VISA1",
    )
    assert event["due_on"] == "2026-09-04"
    assert immigration.list_events(house, overdue_on="2026-09-05")[0]["id"] == event["id"]
    reported = immigration.report_event(house, ACTOR, int(event["id"]), on="2026-09-07")
    assert reported["late_days"] == 3
    with pytest.raises(StateError):
        immigration.report_event(house, ACTOR, int(event["id"]), on="2026-09-08")
    with pytest.raises(ValidationError):  # exactly one scope
        immigration.record_event(house, ACTOR, kind="absence", occurred_on="2026-09-10")
    licence_event = immigration.record_event(
        house,
        ACTOR,
        kind="address_change",
        occurred_on="2026-09-10",
        licence_code="LIC1",
    )
    assert licence_event["licence_code"] == "LIC1"
    assert len(immigration.list_events(house, unreported=True)) == 1


def test_reports(house: sqlite3.Connection) -> None:
    granted(house)
    immigration.record_check(
        house,
        ACTOR,
        "ANA",
        kind="online_share_code",
        outcome="clear",
        checked_on="2026-08-20",
        permission_until="2027-01-31",
    )
    horizon = immigration.expiry_horizon(house, on="2026-12-01", within_days=90)
    kinds = {entry["kind"] for entry in horizon}
    assert "visa" in kinds and "right_to_work" in kinds
    pipeline = immigration.pipeline_report(house)
    assert pipeline[0]["status"] == "granted"
    costs = immigration.costs_report(house)
    assert costs[0]["production_code"] == "HAMLET"
    assert costs[0]["paid_cents"] == 29_800 + 51_750
    assert costs[0]["net_cents"] == costs[0]["paid_cents"]
    allocation = immigration.allocation_report(house)
    assert allocation[0]["allocation_used"] == 1
    assert allocation[0]["allocation_left"] == 1


def test_cli_end_to_end(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("person", "add", "ana", "Ana Actor", "ana@example.com", "--discipline", "actor") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert (
        run("immigration", "licence-add", "lic1", "Grand Theatre", "--officer", "House Manager")
        == 0
    )
    assert (
        run(
            "immigration",
            "licence-status",
            "LIC1",
            "active",
            "2026-01-05",
            "--licence-number",
            "SPONSOR-1",
            "--issued-on",
            "2026-01-01",
            "--expires-on",
            "2030-01-01",
            "--rating",
            "A",
            "--allocation",
            "2",
        )
        == 0
    )
    assert run("immigration", "licence-list") == 0
    assert run("immigration", "licence-show", "LIC1") == 0
    assert (
        run(
            "immigration",
            "application-add",
            "visa1",
            "ANA",
            "creative_worker",
            "2026-09-01",
            "2026-12-31",
            "--production",
            "HAMLET",
            "--licence",
            "LIC1",
            "--job-title",
            "Principal actor",
            "--passport-country",
            "Brazil",
            "--passport-expires",
            "2028-01-01",
        )
        == 0
    )
    assert run("immigration", "application-list") == 0
    assert run("immigration", "application-show", "VISA1") == 0
    assert run("immigration", "quote", "VISA1") == 0
    assert run("immigration", "check-submission", "VISA1", "2026-06-10") == 1
    assert run("immigration", "certificate-assign", "VISA1", "cos1", "REF-1", "2026-06-01") == 0
    assert run("immigration", "certificate-list") == 0
    assert run("immigration", "fees-charge", "VISA1", "2026-06-02") == 0
    assert run("immigration", "fee-list", "VISA1") == 0
    # Pay both quoted fees (codes are derived from the application id).
    assert run("immigration", "fee-advance", "FEE-1-APPLICATION", "paid", "2026-06-03") == 0
    assert run("immigration", "fee-advance", "FEE-1-HEALTH", "paid", "2026-06-03") == 0
    assert run("immigration", "check-submission", "VISA1", "2026-06-10") == 0
    assert run("immigration", "application-submit", "VISA1", "2026-06-10") == 0
    assert run("immigration", "application-biometrics", "VISA1", "2026-06-12") == 0
    assert (
        run(
            "immigration",
            "application-decide",
            "VISA1",
            "granted",
            "2026-07-01",
            "--valid-from",
            "2026-08-15",
            "--valid-until",
            "2027-01-31",
        )
        == 0
    )
    assert run("immigration", "application-arrival", "VISA1", "2026-08-25") == 0
    assert (
        run(
            "immigration",
            "rtw-record",
            "ANA",
            "online_share_code",
            "clear",
            "2026-08-20",
            "--permission-until",
            "2027-01-31",
            "--application",
            "VISA1",
        )
        == 0
    )
    assert run("immigration", "rtw-list", "--person", "ANA") == 0
    assert run("immigration", "cover", "ANA", "2026-09-01", "2026-12-31") == 0
    assert run("immigration", "cover", "ANA", "2026-08-01", "2026-12-31") == 1
    assert (
        run(
            "immigration",
            "event-record",
            "arrival",
            "2026-08-25",
            "--application",
            "VISA1",
        )
        == 0
    )
    assert run("immigration", "event-report", "1", "2026-08-30") == 0
    assert run("immigration", "event-list") == 0
    assert run("immigration", "horizon", "2026-12-01") == 0
    assert run("immigration", "pipeline") == 0
    assert run("immigration", "costs") == 0
    assert run("immigration", "allocation") == 0
    assert run("immigration", "licence-allocation", "LIC1", "5", "2026-09-01") == 0
    # Mutations still demand an actor.
    assert run("immigration", "applications-expire", "2027-02-01", actor=None) == 2
    capsys.readouterr()


def test_migration_from_schema_55(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 55:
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
        assert current_version(conn) == SCHEMA_VERSION >= 56
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "sponsor_licences",
            "immigration_applications",
            "certificates_of_sponsorship",
            "immigration_dependants",
            "immigration_fees",
            "right_to_work_checks",
            "immigration_events",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()
