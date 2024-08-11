"""Privacy: DPA gates, DPIA separation, suppression, clocks, holds."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import people, privacy
from cuelight.db import SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

OTHER = "Priya Front"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    people.add_person(
        conn,
        ACTOR,
        code="ana",
        name="Ana Patron",
        email="ana@example.com",
        phone="+44 20 7946 0001",
    )
    people.add_person(conn, ACTOR, code="ben", name="Ben Patron", email="ben@example.com")
    return conn


def active_processor(conn: sqlite3.Connection, code: str = "mailco", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "vendor": "Mail Co",
        "service": "email delivery",
    }
    values.update(overrides)
    privacy.create_processor(conn, ACTOR, **values)  # type: ignore[arg-type]
    privacy.set_dpa(conn, ACTOR, code.upper(), "signed", on="2026-01-10", expires_on="2028-01-09")
    return privacy.set_processor_status(conn, ACTOR, code.upper(), "active", on="2026-01-11")


def activity(conn: sqlite3.Connection, code: str = "news", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "name": "Season newsletter",
        "purpose": "marketing",
        "lawful_basis": "consent",
        "data_categories": "contact,behavioural",
        "retention_months": 24,
        "owner": "Box Office",
        "consent_purpose": "marketing_email",
    }
    values.update(overrides)
    return privacy.create_activity(conn, ACTOR, **values)  # type: ignore[arg-type]


def approved_dpia(conn: sqlite3.Connection, activity_code: str, code: str = "dpia1") -> dict:
    privacy.create_dpia(
        conn,
        ACTOR,
        code=code,
        activity_code=activity_code,
        risk_level="high",
        mitigations="encryption at rest; role-based access",
    )
    privacy.submit_dpia(conn, ACTOR, code.upper(), on="2026-02-01")
    return privacy.decide_dpia(conn, OTHER, code.upper(), outcome="approved", on="2026-02-05")


def request(conn: sqlite3.Connection, code: str = "req1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "person_code": "ANA",
        "kind": "access",
        "received_on": "2026-04-01",
    }
    values.update(overrides)
    return privacy.create_request(conn, ACTOR, **values)  # type: ignore[arg-type]


def started_request(conn: sqlite3.Connection, code: str = "req1", **overrides: object) -> dict:
    request(conn, code, **overrides)
    privacy.verify_request_identity(
        conn, ACTOR, code.upper(), on="2026-04-03", method="passport at box office"
    )
    return privacy.start_request(conn, ACTOR, code.upper(), on="2026-04-04")


# ------------------------------------------------------------------ arithmetic


def test_retention_and_staleness_arithmetic() -> None:
    assert privacy.retention_due_on("2026-01-31", 1) == "2026-02-28"
    assert privacy.retention_due_on("2024-01-31", 1) == "2024-02-29"
    assert privacy.retention_due_on("2026-03-15", 24) == "2028-03-15"
    assert privacy.retention_due_on("2026-12-31", 2) == "2027-02-28"
    assert privacy.consent_stale_on("2024-02-29") == "2026-02-28"
    with pytest.raises(ValidationError):
        privacy.retention_due_on("2026-01-01", 0)


def test_breach_deadline_arithmetic() -> None:
    assert privacy.breach_deadline("2026-05-01T09:30") == "2026-05-04T09:30"
    assert privacy.breach_deadline("2026-12-30T23:00") == "2027-01-02T23:00"


def test_suppression_normalisation() -> None:
    assert privacy.normalise_suppression_value("email", " Ana@Example.COM ") == ("ana@example.com")
    assert privacy.normalise_suppression_value("sms", "+44 (20) 7946-0001") == "+442079460001"
    assert privacy.normalise_suppression_value("post", "  1  High   Street ") == "1 high street"
    with pytest.raises(ValidationError):
        privacy.normalise_suppression_value("sms", "not a phone")
    with pytest.raises(ValidationError):
        privacy.normalise_suppression_value("email", "not-an-email")
    with pytest.raises(ValidationError):
        privacy.normalise_suppression_value("post", "   ")


# ------------------------------------------------------------------ processors


def test_processor_activation_needs_signed_dpa(house: sqlite3.Connection) -> None:
    privacy.create_processor(house, ACTOR, code="mailco", vendor="Mail Co", service="email")
    with pytest.raises(StateError, match="signed DPA"):
        privacy.set_processor_status(house, ACTOR, "MAILCO", "active", on="2026-01-11")
    privacy.set_dpa(house, ACTOR, "MAILCO", "sent", on="2026-01-05")
    with pytest.raises(StateError, match="signed DPA"):
        privacy.set_processor_status(house, ACTOR, "MAILCO", "active", on="2026-01-11")
    signed = privacy.set_dpa(
        house, ACTOR, "MAILCO", "signed", on="2026-01-10", expires_on="2028-01-09"
    )
    assert signed["review_due_on"] == "2027-01-10"
    active = privacy.set_processor_status(house, ACTOR, "MAILCO", "active", on="2026-01-11")
    assert active["status"] == "active"
    with pytest.raises(ConflictError):
        privacy.create_processor(house, ACTOR, code="MAILCO", vendor="Again", service="x")
    with pytest.raises(NotFoundError):
        privacy.get_processor(house, "NOPE")


def test_processor_transfer_mechanism_gate(house: sqlite3.Connection) -> None:
    privacy.create_processor(
        house, ACTOR, code="usco", vendor="US Co", service="analytics", country="US"
    )
    privacy.set_dpa(house, ACTOR, "USCO", "signed", on="2026-01-10", expires_on="2028-01-09")
    with pytest.raises(StateError, match="transfer mechanism"):
        privacy.set_processor_status(house, ACTOR, "USCO", "active", on="2026-01-11")
    active = privacy.set_processor_status(
        house, ACTOR, "USCO", "active", on="2026-01-11", transfer_mechanism="scc"
    )
    assert active["transfer_mechanism"] == "scc"
    assert active["transfer_required"] is True
    with pytest.raises(ValidationError, match="domestic"):
        privacy.create_processor(
            house,
            ACTOR,
            code="gbco",
            vendor="GB Co",
            service="x",
            country="GB",
            transfer_mechanism="scc",
        )
    with pytest.raises(ValidationError, match="two-letter"):
        privacy.create_processor(house, ACTOR, code="bad", vendor="Bad", service="x", country="USA")


def test_dpa_expiry_suspends_and_review_cycle(house: sqlite3.Connection) -> None:
    active_processor(house)
    reviewed = privacy.review_processor(house, ACTOR, "MAILCO", on="2026-06-01")
    assert reviewed["review_due_on"] == "2027-06-01"
    assert reviewed["last_reviewed_on"] == "2026-06-01"
    expired = privacy.set_dpa(house, ACTOR, "MAILCO", "expired", on="2028-01-10")
    assert expired["status"] == "suspended"
    with pytest.raises(StateError, match="signed DPA"):
        privacy.set_processor_status(house, ACTOR, "MAILCO", "active", on="2028-01-11")
    privacy.set_dpa(house, ACTOR, "MAILCO", "signed", on="2028-01-12", expires_on="2030-01-11")
    assert (
        privacy.set_processor_status(house, ACTOR, "MAILCO", "active", on="2028-01-13")["status"]
        == "active"
    )
    with pytest.raises(ValidationError, match="note"):
        privacy.set_processor_status(house, ACTOR, "MAILCO", "retired", on="2028-02-01")
    retired = privacy.set_processor_status(
        house, ACTOR, "MAILCO", "retired", on="2028-02-01", note="contract ended"
    )
    assert retired["status"] == "retired"
    with pytest.raises(StateError):
        privacy.review_processor(house, ACTOR, "MAILCO", on="2028-03-01")
    assert [p["code"] for p in privacy.list_processors(house, status="retired")] == ["MAILCO"]


def test_dpa_transition_rules(house: sqlite3.Connection) -> None:
    privacy.create_processor(house, ACTOR, code="mailco", vendor="Mail Co", service="email")
    with pytest.raises(StateError):
        privacy.set_dpa(house, ACTOR, "MAILCO", "expired", on="2026-01-05")
    with pytest.raises(ValidationError, match="expires_on"):
        privacy.set_dpa(house, ACTOR, "MAILCO", "signed", on="2026-01-10")
    with pytest.raises(ValidationError, match="follow"):
        privacy.set_dpa(house, ACTOR, "MAILCO", "signed", on="2026-01-10", expires_on="2026-01-10")
    privacy.set_dpa(house, ACTOR, "MAILCO", "sent", on="2026-01-05")
    back = privacy.set_dpa(house, ACTOR, "MAILCO", "none", on="2026-01-06")
    assert back["dpa_sent_on"] is None


def test_expired_dpa_blocks_activation_by_date(house: sqlite3.Connection) -> None:
    privacy.create_processor(house, ACTOR, code="mailco", vendor="Mail Co", service="email")
    privacy.set_dpa(house, ACTOR, "MAILCO", "signed", on="2026-01-10", expires_on="2026-06-30")
    with pytest.raises(StateError, match="expired"):
        privacy.set_processor_status(house, ACTOR, "MAILCO", "active", on="2026-07-01")


# ------------------------------------------------------------------ activities


def test_activity_consent_basis_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError, match="consent purpose"):
        activity(house, consent_purpose=None)
    with pytest.raises(ValidationError, match="only a consent-basis"):
        activity(house, lawful_basis="contract", consent_purpose="marketing_email")
    with pytest.raises(ValidationError, match="data_categories"):
        activity(house, data_categories="contact,secret")
    with pytest.raises(ValidationError, match="repeat"):
        activity(house, data_categories="contact,contact")
    created = activity(house)
    assert created["status"] == "draft"
    assert created["categories"] == ["contact", "behavioural"]
    assert privacy.activate_activity(house, ACTOR, "NEWS", on="2026-01-12")["status"] == ("active")
    with pytest.raises(StateError):
        privacy.activate_activity(house, ACTOR, "NEWS", on="2026-01-13")
    due = privacy.record_retention_due(house, "NEWS", created_on="2026-01-31")
    assert due["due_on"] == "2028-01-31"


def test_activity_processor_gate(house: sqlite3.Connection) -> None:
    privacy.create_processor(house, ACTOR, code="mailco", vendor="Mail Co", service="email")
    activity(house, processor_code="MAILCO")
    check = privacy.check_activity(house, "NEWS", on="2026-01-12")
    assert check["ready"] is False
    assert any("prospect" in reason for reason in check["reasons"])
    with pytest.raises(StateError, match="cannot activate"):
        privacy.activate_activity(house, ACTOR, "NEWS", on="2026-01-12")
    privacy.set_dpa(house, ACTOR, "MAILCO", "signed", on="2026-01-10", expires_on="2026-12-31")
    privacy.set_processor_status(house, ACTOR, "MAILCO", "active", on="2026-01-11")
    assert privacy.check_activity(house, "NEWS", on="2026-06-01")["ready"] is True
    # The DPA lapsing under a live activity re-opens the gate.
    privacy.activate_activity(house, ACTOR, "NEWS", on="2026-06-01")
    late = privacy.check_activity(house, "NEWS", on="2027-01-15")
    assert late["ready"] is False
    assert any("DPA expired" in reason for reason in late["reasons"])
    with pytest.raises(StateError, match="only a draft"):
        privacy.link_processor(house, ACTOR, "NEWS", None)


def test_activity_link_and_retire(house: sqlite3.Connection) -> None:
    active_processor(house)
    activity(house)
    linked = privacy.link_processor(house, ACTOR, "NEWS", "MAILCO")
    assert linked["processor_code"] == "MAILCO"
    cleared = privacy.link_processor(house, ACTOR, "NEWS", None)
    assert cleared["processor_code"] is None
    privacy.activate_activity(house, ACTOR, "NEWS", on="2026-01-12")
    with pytest.raises(ValidationError, match="precede activation"):
        privacy.retire_activity(house, ACTOR, "NEWS", on="2026-01-01")
    retired = privacy.retire_activity(house, ACTOR, "NEWS", on="2027-01-01", note="replaced")
    assert retired["status"] == "retired"
    with pytest.raises(StateError):
        privacy.retire_activity(house, ACTOR, "NEWS", on="2027-02-01")
    assert [a["code"] for a in privacy.list_activities(house, status="retired")] == ["NEWS"]


# ----------------------------------------------------------------------- DPIAs


def test_dpia_gate_and_separation(house: sqlite3.Connection) -> None:
    activity(
        house,
        code="access-scheme",
        lawful_basis="legitimate_interests",
        consent_purpose=None,
        data_categories="identity,accessibility,health",
        special_category=True,
    )
    check = privacy.check_activity(house, "ACCESS-SCHEME", on="2026-01-12")
    assert check["ready"] is False
    assert any("DPIA" in reason for reason in check["reasons"])
    privacy.create_dpia(house, ACTOR, code="dpia1", activity_code="ACCESS-SCHEME", mitigations="")
    with pytest.raises(ValidationError, match="mitigations"):
        privacy.submit_dpia(house, ACTOR, "DPIA1", on="2026-02-01")
    privacy.submit_dpia(house, ACTOR, "DPIA1", on="2026-02-01", mitigations="role-based access")
    # The author cannot decide their own assessment.
    with pytest.raises(StateError, match="cannot decide"):
        privacy.decide_dpia(house, ACTOR, "DPIA1", outcome="approved", on="2026-02-05")
    approved = privacy.decide_dpia(house, OTHER, "DPIA1", outcome="approved", on="2026-02-05")
    assert approved["approver"] == OTHER
    assert approved["review_due_on"] == "2027-02-05"
    assert privacy.check_activity(house, "ACCESS-SCHEME", on="2026-06-01")["ready"] is True
    privacy.activate_activity(house, ACTOR, "ACCESS-SCHEME", on="2026-06-01")
    # Approval ageing past its review date re-opens the gate.
    aged = privacy.check_activity(house, "ACCESS-SCHEME", on="2027-03-01")
    assert aged["ready"] is False
    assert any("review fell due" in reason for reason in aged["reasons"])
    register = privacy.activity_register(house, on="2027-03-01")
    row = next(r for r in register if r["activity_code"] == "ACCESS-SCHEME")
    assert row["gates_ok"] is False
    assert row["latest_dpia_status"] == "approved"


def test_dpia_rejection_and_large_scale(house: sqlite3.Connection) -> None:
    activity(
        house,
        code="profiling",
        lawful_basis="legitimate_interests",
        consent_purpose=None,
        large_scale=True,
    )
    privacy.create_dpia(
        house, ACTOR, code="dpia2", activity_code="PROFILING", mitigations="opt-out honoured"
    )
    privacy.submit_dpia(house, ACTOR, "DPIA2", on="2026-02-01")
    with pytest.raises(ValidationError, match="note"):
        privacy.decide_dpia(house, OTHER, "DPIA2", outcome="rejected", on="2026-02-05")
    rejected = privacy.decide_dpia(
        house, OTHER, "DPIA2", outcome="rejected", on="2026-02-05", note="too intrusive"
    )
    assert rejected["status"] == "rejected"
    assert privacy.check_activity(house, "PROFILING", on="2026-02-06")["ready"] is False
    approved_dpia(house, "PROFILING", code="dpia3")
    assert privacy.check_activity(house, "PROFILING", on="2026-06-01")["ready"] is True
    assert [d["code"] for d in privacy.list_dpias(house, status="rejected")] == ["DPIA2"]
    with pytest.raises(StateError):
        privacy.submit_dpia(house, ACTOR, "DPIA2", on="2026-03-01")
    with pytest.raises(NotFoundError):
        privacy.get_dpia(house, "NOPE")


# ------------------------------------------------------- consents/suppression


def test_consent_lifecycle_and_history(house: sqlite3.Connection) -> None:
    granted = privacy.grant_consent(
        house,
        ACTOR,
        person_code="ANA",
        purpose="marketing_email",
        source="box-office",
        captured_on="2026-01-15",
    )
    assert granted["stale_on"] == "2028-01-15"
    refreshed = privacy.grant_consent(
        house,
        ACTOR,
        person_code="ANA",
        purpose="marketing_email",
        source="website",
        captured_on="2027-06-01",
    )
    assert refreshed["id"] != granted["id"]
    history = privacy.list_consents(house, person_code="ANA", purpose="marketing_email")
    assert [row["status"] for row in history] == ["superseded", "granted"]
    withdrawn = privacy.withdraw_consent(
        house, ACTOR, person_code="ANA", purpose="marketing_email", on="2027-07-01"
    )
    assert withdrawn["status"] == "withdrawn"
    with pytest.raises(StateError, match="no live"):
        privacy.withdraw_consent(
            house, ACTOR, person_code="ANA", purpose="marketing_email", on="2027-07-02"
        )
    regranted = privacy.grant_consent(
        house,
        ACTOR,
        person_code="ANA",
        purpose="marketing_email",
        source="phone",
        captured_on="2027-08-01",
    )
    assert regranted["status"] == "granted"
    statuses = [
        row["status"]
        for row in privacy.list_consents(house, person_code="ANA", purpose="marketing_email")
    ]
    assert statuses == ["superseded", "withdrawn", "granted"]


def test_can_contact_suppression_wins_over_consent(house: sqlite3.Connection) -> None:
    privacy.grant_consent(
        house,
        ACTOR,
        person_code="ANA",
        purpose="marketing_email",
        source="box-office",
        captured_on="2026-01-15",
    )
    answer = privacy.can_contact(house, "ANA", "marketing_email", on="2026-02-01")
    assert answer["allowed"] is True
    privacy.add_suppression(
        house,
        ACTOR,
        channel="email",
        value="ANA@example.com",
        reason="opt_out",
        added_on="2026-03-01",
    )
    blocked = privacy.can_contact(house, "ANA", "marketing_email", on="2026-03-02")
    assert blocked["allowed"] is False
    assert blocked["suppressed"] is True
    assert blocked["suppression_reason"] == "opt_out"
    assert blocked["consent_status"] == "granted"
    # Refreshing consent does not beat suppression.
    privacy.grant_consent(
        house,
        ACTOR,
        person_code="ANA",
        purpose="marketing_email",
        source="website",
        captured_on="2026-03-05",
    )
    assert privacy.can_contact(house, "ANA", "marketing_email", on="2026-03-06")["allowed"] is False
    privacy.lift_suppression(
        house,
        ACTOR,
        channel="email",
        value="ana@example.com",
        on="2026-04-01",
        note="patron re-subscribed in person",
    )
    assert privacy.can_contact(house, "ANA", "marketing_email", on="2026-04-02")["allowed"] is True


def test_can_contact_stale_withdrawn_and_missing(house: sqlite3.Connection) -> None:
    missing = privacy.can_contact(house, "BEN", "research", on="2026-01-01")
    assert missing["allowed"] is False
    assert missing["consent_status"] == "none"
    privacy.grant_consent(
        house,
        ACTOR,
        person_code="ANA",
        purpose="marketing_sms",
        source="box-office",
        captured_on="2024-01-15",
    )
    fresh = privacy.can_contact(house, "ANA", "marketing_sms", on="2026-01-14")
    assert fresh["allowed"] is True
    stale = privacy.can_contact(house, "ANA", "marketing_sms", on="2026-01-15")
    assert stale["allowed"] is False
    assert stale["stale"] is True
    assert stale["needs_refresh"] is True
    privacy.withdraw_consent(
        house, ACTOR, person_code="ANA", purpose="marketing_sms", on="2026-02-01"
    )
    withdrawn = privacy.can_contact(house, "ANA", "marketing_sms", on="2026-02-02")
    assert withdrawn["allowed"] is False
    assert withdrawn["consent_status"] == "withdrawn"
    # Ben has no phone on record: SMS cannot be checked or sent.
    privacy.grant_consent(
        house,
        ACTOR,
        person_code="BEN",
        purpose="marketing_sms",
        source="box-office",
        captured_on="2026-01-15",
    )
    no_phone = privacy.can_contact(house, "BEN", "marketing_sms", on="2026-02-01")
    assert no_phone["allowed"] is False
    assert any("no sms contact" in reason for reason in no_phone["reasons"])


def test_suppression_rules(house: sqlite3.Connection) -> None:
    entry = privacy.add_suppression(
        house,
        ACTOR,
        channel="sms",
        value="+44 20 7946 0001",
        reason="complaint",
        added_on="2026-03-01",
    )
    assert entry["value"] == "+442079460001"
    with pytest.raises(ConflictError):
        privacy.add_suppression(
            house,
            ACTOR,
            channel="sms",
            value="+442079460001",
            reason="opt_out",
            added_on="2026-03-02",
        )
    checked = privacy.check_suppression(house, channel="sms", value="+44 2079460001")
    assert checked["suppressed"] is True
    assert checked["reason"] == "complaint"
    privacy.add_suppression(
        house,
        ACTOR,
        channel="email",
        value="gone@example.com",
        reason="deceased",
        added_on="2026-03-01",
    )
    with pytest.raises(StateError, match="cannot be lifted"):
        privacy.lift_suppression(
            house,
            ACTOR,
            channel="email",
            value="gone@example.com",
            on="2026-04-01",
            note="mistake",
        )
    with pytest.raises(NotFoundError):
        privacy.lift_suppression(
            house,
            ACTOR,
            channel="email",
            value="nobody@example.com",
            on="2026-04-01",
            note="x",
        )
    assert len(privacy.list_suppression(house, status="active")) == 2
    assert (
        privacy.check_suppression(house, channel="email", value="ana@example.com")["suppressed"]
        is False
    )


def test_consent_summary_counts(house: sqlite3.Connection) -> None:
    privacy.grant_consent(
        house,
        ACTOR,
        person_code="ANA",
        purpose="marketing_email",
        source="box-office",
        captured_on="2024-01-15",
    )
    privacy.grant_consent(
        house,
        ACTOR,
        person_code="BEN",
        purpose="marketing_email",
        source="website",
        captured_on="2026-01-15",
    )
    privacy.add_suppression(
        house,
        ACTOR,
        channel="email",
        value="ben@example.com",
        reason="opt_out",
        added_on="2026-02-01",
    )
    privacy.grant_consent(
        house,
        ACTOR,
        person_code="ANA",
        purpose="research",
        source="survey",
        captured_on="2026-01-15",
    )
    privacy.withdraw_consent(house, ACTOR, person_code="ANA", purpose="research", on="2026-02-01")
    summary = {row["purpose"]: row for row in privacy.consent_summary(house, on="2026-06-01")}
    email = summary["marketing_email"]
    assert email["granted"] == 2
    assert email["stale"] == 1
    assert email["suppressed"] == 1
    assert email["contactable"] == 0
    assert summary["research"]["withdrawn"] == 1
    assert summary["photo_use"]["granted"] == 0


# ----------------------------------------------------------- subject requests


def test_request_deadline_and_extension_rules(house: sqlite3.Connection) -> None:
    created = request(house)
    assert created["due_on"] == "2026-05-01"
    assert created["status"] == "received"
    extended = privacy.extend_request(
        house, ACTOR, "REQ1", on="2026-04-20", reason="complex archive search"
    )
    assert extended["due_on"] == "2026-06-30"
    assert extended["extended"] is True
    with pytest.raises(StateError, match="already extended"):
        privacy.extend_request(house, ACTOR, "REQ1", on="2026-04-21", reason="again")
    request(house, code="req2", received_on="2026-04-01")
    with pytest.raises(StateError, match="too late"):
        privacy.extend_request(house, ACTOR, "REQ2", on="2026-05-02", reason="late")
    # Extending on the due date itself is still in time.
    on_the_day = privacy.extend_request(
        house, ACTOR, "REQ2", on="2026-05-01", reason="just in time"
    )
    assert on_the_day["due_on"] == "2026-06-30"
    request(house, code="req3", received_on="2026-04-01")
    with pytest.raises(ValidationError, match="precede receipt"):
        privacy.extend_request(house, ACTOR, "REQ3", on="2026-03-01", reason="early")


def test_request_identity_gate_and_fulfilment(house: sqlite3.Connection) -> None:
    request(house)
    with pytest.raises(StateError, match="identity"):
        privacy.start_request(house, ACTOR, "REQ1", on="2026-04-02")
    with pytest.raises(StateError, match="identity"):
        privacy.fulfil_request(house, ACTOR, "REQ1", on="2026-04-02", response_summary="sent")
    verified = privacy.verify_request_identity(
        house, ACTOR, "REQ1", on="2026-04-03", method="passport at box office"
    )
    assert verified["status"] == "verifying"
    with pytest.raises(StateError, match=r"already verified|was verified"):
        privacy.verify_request_identity(house, ACTOR, "REQ1", on="2026-04-04", method="again")
    with pytest.raises(StateError, match="start it"):
        privacy.fulfil_request(house, ACTOR, "REQ1", on="2026-04-04", response_summary="sent")
    privacy.start_request(house, ACTOR, "REQ1", on="2026-04-04")
    fulfilled = privacy.fulfil_request(
        house,
        ACTOR,
        "REQ1",
        on="2026-04-20",
        response_summary="subject access pack sent",
        records_affected=34,
    )
    assert fulfilled["status"] == "fulfilled"
    assert fulfilled["records_affected"] == 34
    with pytest.raises(StateError, match="no longer moves"):
        privacy.refuse_request(house, ACTOR, "REQ1", on="2026-04-21", grounds="x")


def test_erasure_blocked_by_legal_hold(house: sqlite3.Connection) -> None:
    started_request(house, kind="erasure")
    privacy.place_hold(
        house,
        ACTOR,
        code="hold1",
        reason="box-office dispute in litigation",
        placed_on="2026-04-05",
        person_code="ANA",
    )
    with pytest.raises(StateError, match="legal hold"):
        privacy.fulfil_request(house, ACTOR, "REQ1", on="2026-04-20", response_summary="erased")
    privacy.release_hold(house, ACTOR, "HOLD1", on="2026-04-25", note="dispute settled")
    fulfilled = privacy.fulfil_request(
        house, ACTOR, "REQ1", on="2026-04-26", response_summary="erased", records_affected=9
    )
    assert fulfilled["status"] == "fulfilled"


def test_erasure_blocked_by_retention_obligation(house: sqlite3.Connection) -> None:
    started_request(
        house, kind="erasure", hold_reason="open subscription contract until 2027-01-31"
    )
    with pytest.raises(StateError, match=r"retention|blocked"):
        privacy.fulfil_request(house, ACTOR, "REQ1", on="2026-04-20", response_summary="erased")
    refused = privacy.refuse_request(
        house,
        ACTOR,
        "REQ1",
        on="2026-04-21",
        grounds="erasure refused while the contract runs; restriction applied instead",
    )
    assert refused["status"] == "refused"
    assert refused["refusal_grounds"]


def test_request_fee_rules(house: sqlite3.Connection) -> None:
    started_request(house)
    with pytest.raises(ValidationError, match="manifestly unfounded"):
        privacy.set_request_fee(house, ACTOR, "REQ1", fee_cents=1500)
    charged = privacy.set_request_fee(
        house, ACTOR, "REQ1", fee_cents=1500, manifestly_unfounded=True
    )
    assert charged["fee_outstanding_cents"] == 1500
    with pytest.raises(StateError, match="fee is outstanding"):
        privacy.fulfil_request(house, ACTOR, "REQ1", on="2026-04-20", response_summary="sent")
    paid = privacy.pay_request_fee(house, ACTOR, "REQ1", on="2026-04-19")
    assert paid["fee_outstanding_cents"] == 0
    with pytest.raises(StateError, match="no fee outstanding"):
        privacy.pay_request_fee(house, ACTOR, "REQ1", on="2026-04-19")
    assert (
        privacy.fulfil_request(house, ACTOR, "REQ1", on="2026-04-20", response_summary="sent")[
            "status"
        ]
        == "fulfilled"
    )
    # Waiving is the other way past the gate.
    started_request(house, code="req2")
    privacy.set_request_fee(
        house, ACTOR, "REQ2", fee_cents=1500, manifestly_unfounded=True, waived=True
    )
    assert privacy.get_request(house, "REQ2")["fee_outstanding_cents"] == 0


def test_overdue_requests_report(house: sqlite3.Connection) -> None:
    request(house, code="req1", received_on="2026-04-01")
    request(house, code="req2", kind="erasure", received_on="2026-04-10")
    started_request(house, code="req3", received_on="2026-03-01")
    privacy.fulfil_request(house, ACTOR, "REQ3", on="2026-03-20", response_summary="sent")
    overdue = privacy.overdue_requests(house, on="2026-05-15")
    assert [row["request_code"] for row in overdue] == ["REQ1", "REQ2"]
    assert overdue[0]["days_late"] == 14
    assert overdue[1]["days_late"] == 5
    assert privacy.overdue_requests(house, on="2026-04-15") == []
    withdrawn = privacy.withdraw_request(house, ACTOR, "REQ1", on="2026-05-16")
    assert withdrawn["status"] == "withdrawn"
    assert [r["code"] for r in privacy.list_requests(house, status="withdrawn")] == ["REQ1"]


# ---------------------------------------------------- legal holds / disposal


def test_legal_hold_scope_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        privacy.place_hold(house, ACTOR, code="h1", reason="x", placed_on="2026-04-01")
    activity(house)
    with pytest.raises(ValidationError, match="exactly one"):
        privacy.place_hold(
            house,
            ACTOR,
            code="h1",
            reason="x",
            placed_on="2026-04-01",
            person_code="ANA",
            activity_code="NEWS",
        )
    hold = privacy.place_hold(
        house,
        ACTOR,
        code="h1",
        reason="regulator inquiry",
        placed_on="2026-04-01",
        activity_code="NEWS",
    )
    assert hold["activity_code"] == "NEWS"
    assert hold["placed_by"] == ACTOR
    with pytest.raises(ValidationError, match="precede"):
        privacy.release_hold(house, ACTOR, "H1", on="2026-03-01", note="early")
    released = privacy.release_hold(house, ACTOR, "H1", on="2026-05-01", note="inquiry closed")
    assert released["status"] == "released"
    with pytest.raises(StateError):
        privacy.release_hold(house, ACTOR, "H1", on="2026-05-02", note="again")
    assert [h["code"] for h in privacy.list_holds(house, status="released")] == ["H1"]


def test_disposal_review_rules(house: sqlite3.Connection) -> None:
    activity(house)
    privacy.activate_activity(house, ACTOR, "NEWS", on="2026-01-12")
    review = privacy.record_disposal_review(
        house,
        ACTOR,
        code="disp1",
        activity_code="NEWS",
        period_label="2024",
        records_due=120,
        reviewed_on="2026-01-15",
        action="deleted",
    )
    assert review["action"] == "deleted"
    with pytest.raises(ConflictError, match="already reviewed"):
        privacy.record_disposal_review(
            house,
            ACTOR,
            code="disp2",
            activity_code="NEWS",
            period_label="2024",
            records_due=1,
            reviewed_on="2026-01-16",
            action="deleted",
        )
    with pytest.raises(ValidationError, match="reason"):
        privacy.record_disposal_review(
            house,
            ACTOR,
            code="disp3",
            activity_code="NEWS",
            period_label="2025",
            records_due=10,
            reviewed_on="2026-01-15",
            action="retained_with_reason",
            next_review_on="2026-07-15",
        )
    with pytest.raises(ValidationError, match="twelve months"):
        privacy.record_disposal_review(
            house,
            ACTOR,
            code="disp3",
            activity_code="NEWS",
            period_label="2025",
            records_due=10,
            reviewed_on="2026-01-15",
            action="retained_with_reason",
            reason="audit",
            next_review_on="2027-06-01",
        )
    retained = privacy.record_disposal_review(
        house,
        ACTOR,
        code="disp3",
        activity_code="NEWS",
        period_label="2025",
        records_due=10,
        reviewed_on="2026-01-15",
        action="retained_with_reason",
        reason="gift-aid audit",
        next_review_on="2026-07-15",
    )
    assert retained["next_review_on"] == "2026-07-15"
    assert len(privacy.list_disposal_reviews(house, activity_code="NEWS")) == 2


def test_disposal_blocked_by_activity_hold(house: sqlite3.Connection) -> None:
    activity(house)
    privacy.activate_activity(house, ACTOR, "NEWS", on="2026-01-12")
    privacy.place_hold(
        house,
        ACTOR,
        code="hold1",
        reason="litigation",
        placed_on="2026-02-01",
        activity_code="NEWS",
    )
    with pytest.raises(StateError, match="legal hold"):
        privacy.record_disposal_review(
            house,
            ACTOR,
            code="disp1",
            activity_code="NEWS",
            period_label="2024",
            records_due=50,
            reviewed_on="2026-02-15",
            action="anonymised",
        )
    # Retaining under the hold is the honest action and is allowed.
    retained = privacy.record_disposal_review(
        house,
        ACTOR,
        code="disp1",
        activity_code="NEWS",
        period_label="2024",
        records_due=50,
        reviewed_on="2026-02-15",
        action="retained_with_reason",
        reason="legal hold HOLD1",
        next_review_on="2026-08-15",
    )
    assert retained["action"] == "retained_with_reason"


def test_retention_due_report(house: sqlite3.Connection) -> None:
    activity(house)
    privacy.activate_activity(house, ACTOR, "NEWS", on="2026-01-12")
    activity(
        house,
        code="tickets",
        lawful_basis="contract",
        consent_purpose=None,
        data_categories="identity,financial,ticketing",
        retention_months=84,
    )
    privacy.activate_activity(house, ACTOR, "TICKETS", on="2026-01-12")
    privacy.record_disposal_review(
        house,
        ACTOR,
        code="disp1",
        activity_code="TICKETS",
        period_label="2019",
        records_due=900,
        reviewed_on="2026-01-15",
        action="retained_with_reason",
        reason="tax audit",
        next_review_on="2026-04-15",
    )
    due = privacy.retention_due(house, on="2026-05-01")
    codes = [row["activity_code"] for row in due]
    assert codes[0] == "NEWS"  # never reviewed sorts first
    assert "TICKETS" in codes
    tickets = next(row for row in due if row["activity_code"] == "TICKETS")
    assert tickets["days_overdue"] == 16
    assert tickets["never_reviewed"] is False
    assert privacy.retention_due(house, on="2026-04-01")[0]["activity_code"] == "NEWS"


def test_processor_horizon_report(house: sqlite3.Connection) -> None:
    active_processor(house)
    privacy.create_processor(house, ACTOR, code="oldco", vendor="Old Co", service="printing")
    privacy.set_dpa(house, ACTOR, "OLDCO", "signed", on="2025-06-01", expires_on="2026-05-31")
    horizon = privacy.processor_horizon(house, on="2026-05-01", within_days=90)
    kinds = {(row["processor_code"], row["kind"]) for row in horizon}
    assert ("OLDCO", "dpa_expiry") in kinds
    assert ("MAILCO", "dpa_expiry") not in kinds
    overdue = privacy.processor_horizon(house, on="2026-06-15", within_days=90)
    old = next(row for row in overdue if row["processor_code"] == "OLDCO")
    assert old["overdue"] is True
    assert old["days_until_due"] == -15


# ------------------------------------------------------------------- breaches


def breach(conn: sqlite3.Connection, code: str = "br1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "summary": "mailing list exported to the wrong address",
        "discovered_at": "2026-05-01T09:30",
        "kind": "confidentiality",
        "affected_count": 420,
        "risk": "high",
    }
    values.update(overrides)
    return privacy.create_breach(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_breach_72h_clock_and_lateness(house: sqlite3.Connection) -> None:
    created = breach(house)
    assert created["regulator_deadline_at"] == "2026-05-04T09:30"
    assert created["regulator_late"] is None
    clock = privacy.breach_clock(house, now="2026-05-03T09:30")
    assert clock[0]["hours_left"] == 24.0
    assert clock[0]["overdue"] is False
    late_clock = privacy.breach_clock(house, now="2026-05-05T09:30")
    assert late_clock[0]["overdue"] is True
    assert late_clock[0]["hours_left"] == -24.0
    notified = privacy.notify_regulator(
        house, ACTOR, "BR1", at="2026-05-04T10:30", reference="ICO-123"
    )
    assert notified["regulator_late"] is True
    assert notified["regulator_notified_after_minutes"] == 73 * 60
    with pytest.raises(StateError, match=r"already|was notified|notified at"):
        privacy.notify_regulator(house, ACTOR, "BR1", at="2026-05-04T11:00")
    breach(house, code="br2", discovered_at="2026-05-01T09:30", risk="medium")
    in_time = privacy.notify_regulator(house, ACTOR, "BR2", at="2026-05-04T09:30")
    assert in_time["regulator_late"] is False
    assert in_time["regulator_notified_after_minutes"] == 72 * 60


def test_breach_close_gates(house: sqlite3.Connection) -> None:
    breach(house)
    with pytest.raises(StateError, match="not contained"):
        privacy.close_breach(
            house, ACTOR, "BR1", at="2026-05-10T12:00", root_cause="x", lessons="y"
        )
    privacy.contain_breach(house, ACTOR, "BR1", at="2026-05-01T11:00")
    with pytest.raises(StateError, match="regulator must be notified"):
        privacy.close_breach(
            house, ACTOR, "BR1", at="2026-05-10T12:00", root_cause="x", lessons="y"
        )
    privacy.notify_regulator(house, ACTOR, "BR1", at="2026-05-02T10:00")
    with pytest.raises(StateError, match="affected people"):
        privacy.close_breach(
            house, ACTOR, "BR1", at="2026-05-10T12:00", root_cause="x", lessons="y"
        )
    privacy.notify_subjects(house, ACTOR, "BR1", on="2026-05-03")
    with pytest.raises(ValidationError):
        privacy.close_breach(house, ACTOR, "BR1", at="2026-05-10T12:00", root_cause="", lessons="y")
    closed = privacy.close_breach(
        house,
        ACTOR,
        "BR1",
        at="2026-05-10T12:00",
        root_cause="export preset included the full list",
        lessons="exports need a second pair of eyes",
    )
    assert closed["status"] == "closed"
    assert privacy.breach_clock(house, now="2026-05-11T09:30") == []
    with pytest.raises(StateError, match="closed"):
        privacy.contain_breach(house, ACTOR, "BR1", at="2026-05-11T10:00")


def test_low_risk_breach_closes_without_regulator(house: sqlite3.Connection) -> None:
    breach(house, code="br9", risk="low", kind="availability", affected_count=0)
    privacy.contain_breach(house, ACTOR, "BR9", at="2026-05-01T12:00")
    closed = privacy.close_breach(
        house,
        ACTOR,
        "BR9",
        at="2026-05-02T09:00",
        root_cause="backup job locked the database",
        lessons="stagger backup windows",
    )
    assert closed["status"] == "closed"
    assert closed["regulator_late"] is None
    assert [b["code"] for b in privacy.list_breaches(house, status="closed")] == ["BR9"]
    with pytest.raises(ValidationError, match="precede discovery"):
        breach(house, code="br10")
        privacy.contain_breach(house, ACTOR, "BR10", at="2026-04-01T09:00")
    with pytest.raises(NotFoundError):
        privacy.get_breach(house, "NOPE")


def test_notify_before_contain_keeps_status(house: sqlite3.Connection) -> None:
    breach(house, risk="medium")
    notified = privacy.notify_regulator(house, ACTOR, "BR1", at="2026-05-01T20:00")
    assert notified["status"] == "notified"
    contained = privacy.contain_breach(house, ACTOR, "BR1", at="2026-05-02T08:00")
    assert contained["status"] == "notified"
    assert contained["contained_at"] == "2026-05-02T08:00"
    with pytest.raises(StateError, match="contained"):
        privacy.contain_breach(house, ACTOR, "BR1", at="2026-05-02T09:00")


# ------------------------------------------------------------------------ CLI


def test_cli_privacy_flow(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("person", "add", "ana", "Ana Patron", "ana@example.com") == 0
    assert run("privacy", "processor-add", "mailco", "Mail Co", "email delivery") == 0
    assert run("privacy", "processor-status", "MAILCO", "active", "2026-01-11") == 1
    assert (
        run(
            "privacy",
            "dpa-status",
            "MAILCO",
            "signed",
            "2026-01-10",
            "--expires-on",
            "2028-01-09",
        )
        == 0
    )
    assert run("privacy", "processor-status", "MAILCO", "active", "2026-01-11") == 0
    assert (
        run(
            "privacy",
            "activity-add",
            "news",
            "Newsletter",
            "marketing",
            "consent",
            "contact,behavioural",
            "24",
            "Box Office",
            "--processor",
            "MAILCO",
            "--consent-purpose",
            "marketing_email",
        )
        == 0
    )
    assert run("privacy", "activity-check", "NEWS", "2026-01-12") == 0
    assert run("privacy", "activity-activate", "NEWS", "2026-01-12") == 0
    assert run("privacy", "register", "2026-06-01") == 0
    assert (
        run(
            "privacy",
            "consent-grant",
            "ANA",
            "marketing_email",
            "box-office",
            "2026-01-15",
        )
        == 0
    )
    assert run("privacy", "can-contact", "ANA", "marketing_email", "2026-02-01") == 0
    assert (
        run(
            "privacy",
            "suppression-add",
            "email",
            "ana@example.com",
            "opt_out",
            "2026-03-01",
        )
        == 0
    )
    assert run("privacy", "can-contact", "ANA", "marketing_email", "2026-03-02") == 1
    assert run("privacy", "suppression-check", "email", "ana@example.com") == 1
    assert run("privacy", "consent-summary", "2026-03-02") == 0
    capsys.readouterr()


def test_cli_request_and_breach_flow(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("person", "add", "ana", "Ana Patron", "ana@example.com") == 0
    assert run("privacy", "request-add", "req1", "ANA", "access", "2026-04-01") == 0
    assert run("privacy", "request-start", "REQ1", "2026-04-02") == 1
    assert run("privacy", "request-verify", "REQ1", "2026-04-03", "passport") == 0
    assert run("privacy", "request-start", "REQ1", "2026-04-04") == 0
    assert run("privacy", "overdue-requests", "2026-05-15") == 1
    assert (
        run(
            "privacy",
            "request-fulfil",
            "REQ1",
            "2026-05-16",
            "pack sent",
            "--records-affected",
            "12",
        )
        == 0
    )
    assert run("privacy", "overdue-requests", "2026-05-17") == 0
    assert (
        run(
            "privacy",
            "breach-add",
            "br1",
            "list exported",
            "2026-05-01T09:30",
            "confidentiality",
            "--risk",
            "high",
            "--affected-count",
            "420",
        )
        == 0
    )
    assert run("privacy", "breach-clock", "2026-05-05T09:30") == 1
    assert run("privacy", "breach-contain", "BR1", "2026-05-01T11:00") == 0
    assert run("privacy", "breach-notify-regulator", "BR1", "2026-05-02T10:00") == 0
    assert run("privacy", "breach-notify-subjects", "BR1", "2026-05-03") == 0
    assert (
        run(
            "privacy",
            "breach-close",
            "BR1",
            "2026-05-10T12:00",
            "--root-cause",
            "export preset",
            "--lessons",
            "second pair of eyes",
        )
        == 0
    )
    assert run("privacy", "breach-clock", "2026-05-11T09:30") == 0
    capsys.readouterr()


def test_cli_json_and_errors(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("--json", "privacy", "processor-add", "mailco", "Mail Co", "email") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "MAILCO"
    assert payload["dpa_status"] == "none"
    assert run("privacy", "processor-show", "NOPE") == 1
    capsys.readouterr()
    assert run("privacy", "processor-add", "bad code!", "X", "y") == 2
    capsys.readouterr()
    assert run("privacy", "processor-add", "x1", "X", "y", actor=None) == 2
    capsys.readouterr()
    assert run("--json", "privacy", "processor-list") == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["code"] for row in rows] == ["MAILCO"]


def test_migration_57_and_export_tables(tmp_path: Path) -> None:
    conn = connect(tmp_path / "fresh.db")
    try:
        assert current_version(conn) == SCHEMA_VERSION >= 57
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        for table in (
            "data_processors",
            "processing_activities",
            "privacy_dpias",
            "privacy_consents",
            "suppression_entries",
            "subject_requests",
            "legal_holds",
            "disposal_reviews",
            "data_breaches",
        ):
            assert table in tables
    finally:
        conn.close()
    from cuelight.portability import EXPORT_TABLES

    for table in (
        "data_processors",
        "processing_activities",
        "privacy_dpias",
        "privacy_consents",
        "suppression_entries",
        "subject_requests",
        "legal_holds",
        "disposal_reviews",
        "data_breaches",
    ):
        assert table in EXPORT_TABLES
