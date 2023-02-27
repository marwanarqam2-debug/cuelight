"""Choreo: consent gates, coordinator certification, checks, clearance."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, choreo, people, productions
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house

GRANT = "2026-09-01T10:00"


def add_person(conn: sqlite3.Connection, code: str, *, contract: bool = True) -> None:
    people.add_person(
        conn,
        ACTOR,
        code=code,
        name=code.title(),
        email=f"{code}@example.com",
        disciplines=("actor",),
    )
    if contract:
        signed = people.add_contract(
            conn,
            ACTOR,
            person_code=code.upper(),
            production_code="HAMLET",
            engagement="cast",
            starts_on="2026-09-01",
            ends_on="2026-12-31",
            weekly_fee_cents=50_000,
        )
        people.set_contract_status(conn, ACTOR, int(signed["id"]), "offered")
        people.set_contract_status(conn, ACTOR, int(signed["id"]), "signed")


@pytest.fixture
def house(conn: sqlite3.Connection) -> tuple[sqlite3.Connection, int]:
    make_house(conn)
    performance_id = add_performance(conn)  # 2022-10-01T19:30
    boxoffice.set_performance_status(conn, ACTOR, performance_id, "on_sale")
    for code in ("alice", "ben", "cara", "dan"):
        add_person(conn, code)
    add_person(conn, "fred", contract=False)
    choreo.certify_coordinator(
        conn,
        ACTOR,
        "CARA",
        kind="fight",
        certified_on="2026-01-01",
        expires_on="2027-01-01",
        certifying_body="Fight Guild",
    )
    return conn, performance_id


def duel(conn: sqlite3.Connection, *, risk: str = "high", coordinator: str | None = "CARA") -> None:
    choreo.add_sequence(
        conn,
        ACTOR,
        "HAMLET",
        code="duel",
        name="Act 5 duel",
        kind="fight",
        risk=risk,
        coordinator_code=coordinator,
    )
    choreo.add_participant(conn, ACTOR, "HAMLET", "DUEL", "ALICE")
    choreo.add_participant(conn, ACTOR, "HAMLET", "DUEL", "BEN")


def consent_both(conn: sqlite3.Connection) -> None:
    choreo.grant_consent(conn, ACTOR, "HAMLET", "DUEL", "ALICE", granted_at=GRANT)
    choreo.grant_consent(conn, ACTOR, "HAMLET", "DUEL", "BEN", granted_at=GRANT)


def active_duel(conn: sqlite3.Connection) -> None:
    duel(conn)
    consent_both(conn)
    choreo.set_sequence_status(conn, ACTOR, "HAMLET", "DUEL", "active", as_of="2026-09-15")


def test_certification_overlap_and_listing(house: tuple[sqlite3.Connection, int]) -> None:
    conn, _ = house
    with pytest.raises(ConflictError) as exc:
        choreo.certify_coordinator(
            conn,
            ACTOR,
            "CARA",
            kind="fight",
            certified_on="2026-06-01",
            expires_on="2027-06-01",
        )
    assert exc.value.code == "certification_overlap"
    with pytest.raises(ValidationError):
        choreo.certify_coordinator(
            conn,
            ACTOR,
            "CARA",
            kind="intimacy",
            certified_on="2026-06-01",
            expires_on="2026-01-01",
        )
    assert len(choreo.list_coordinators(conn, kind="fight", as_of="2026-10-01")) == 1
    assert choreo.list_coordinators(conn, kind="fight", as_of="2028-01-01") == []


def test_participant_rules(house: tuple[sqlite3.Connection, int]) -> None:
    conn, _ = house
    duel(conn)
    with pytest.raises(ConflictError):
        choreo.add_participant(conn, ACTOR, "HAMLET", "DUEL", "ALICE")
    with pytest.raises(StateError) as exc:
        choreo.add_participant(conn, ACTOR, "HAMLET", "DUEL", "CARA")  # coordinator
    assert exc.value.code == "coordinator_is_participant"
    with pytest.raises(StateError) as exc:
        choreo.add_participant(conn, ACTOR, "HAMLET", "DUEL", "FRED")  # no contract
    assert exc.value.code == "no_signed_contract"
    with pytest.raises(NotFoundError):
        choreo.get_sequence(conn, "HAMLET", "NOPE")
    with pytest.raises(ConflictError):
        choreo.add_sequence(conn, ACTOR, "HAMLET", code="duel", name="Again", kind="fight")


def test_activation_gates(house: tuple[sqlite3.Connection, int]) -> None:
    conn, _ = house
    duel(conn)
    with pytest.raises(StateError) as exc:
        choreo.set_sequence_status(conn, ACTOR, "HAMLET", "DUEL", "active", as_of="2026-09-15")
    assert exc.value.code == "activation_blocked"
    assert "consent is missing" in exc.value.message
    consent_both(conn)
    active = choreo.set_sequence_status(conn, ACTOR, "HAMLET", "DUEL", "active", as_of="2026-09-15")
    assert active["status"] == "active"
    with pytest.raises(StateError) as exc:
        choreo.set_sequence_status(conn, ACTOR, "HAMLET", "DUEL", "draft")
    assert exc.value.code == "bad_transition"


def test_high_risk_needs_certified_coordinator(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, _ = house
    duel(conn, coordinator=None)
    consent_both(conn)
    with pytest.raises(StateError) as exc:
        choreo.set_sequence_status(conn, ACTOR, "HAMLET", "DUEL", "active", as_of="2026-09-15")
    assert "certified coordinator" in exc.value.message
    # Dan is willing but not certified for fight work.
    choreo.set_coordinator(conn, ACTOR, "HAMLET", "DUEL", "DAN")
    with pytest.raises(StateError) as exc:
        choreo.set_sequence_status(conn, ACTOR, "HAMLET", "DUEL", "active", as_of="2026-09-15")
    assert "not certified" in exc.value.message
    # Cara's certification has expired by 2027-06-01.
    choreo.set_coordinator(conn, ACTOR, "HAMLET", "DUEL", "CARA")
    with pytest.raises(StateError):
        choreo.set_sequence_status(conn, ACTOR, "HAMLET", "DUEL", "active", as_of="2027-06-01")
    assert (
        choreo.set_sequence_status(conn, ACTOR, "HAMLET", "DUEL", "active", as_of="2026-09-15")[
            "status"
        ]
        == "active"
    )
    with pytest.raises(StateError) as exc:
        choreo.set_coordinator(conn, ACTOR, "HAMLET", "DUEL", None)
    assert exc.value.code == "coordinator_required"


def test_intimacy_consent_needs_witness(house: tuple[sqlite3.Connection, int]) -> None:
    conn, _ = house
    choreo.add_sequence(
        conn, ACTOR, "HAMLET", code="kiss", name="The kiss", kind="intimacy", risk="medium"
    )
    choreo.add_participant(conn, ACTOR, "HAMLET", "KISS", "ALICE")
    choreo.add_participant(conn, ACTOR, "HAMLET", "KISS", "BEN")
    with pytest.raises(ValidationError) as exc:
        choreo.grant_consent(conn, ACTOR, "HAMLET", "KISS", "ALICE", granted_at=GRANT)
    assert exc.value.code == "witness_required"
    choreo.grant_consent(
        conn, ACTOR, "HAMLET", "KISS", "ALICE", granted_at=GRANT, witness="Sam Stage"
    )
    with pytest.raises(StateError) as exc:
        choreo.grant_consent(
            conn, ACTOR, "HAMLET", "KISS", "ALICE", granted_at=GRANT, witness="Sam Stage"
        )
    assert exc.value.code == "already_consented"
    with pytest.raises(StateError):
        choreo.grant_consent(
            conn, ACTOR, "HAMLET", "KISS", "DAN", granted_at=GRANT, witness="Sam Stage"
        )


def test_withdrawal_suspends_and_blocks_check(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    active_duel(conn)
    withdrawn = choreo.withdraw_consent(
        conn, ACTOR, "HAMLET", "DUEL", "BEN", withdrawn_at="2026-09-20T10:00"
    )
    assert withdrawn["status"] == "suspended"
    with pytest.raises(StateError) as exc:
        choreo.schedule_check(
            conn,
            ACTOR,
            "HAMLET",
            "DUEL",
            scheduled_for="2026-10-01T18:00",
            performance_id=performance_id,
        )
    assert exc.value.code == "consent_missing"
    with pytest.raises(StateError):
        choreo.withdraw_consent(
            conn, ACTOR, "HAMLET", "DUEL", "BEN", withdrawn_at="2026-09-21T10:00"
        )
    # Re-consent and reactivation restore the sequence.
    choreo.grant_consent(conn, ACTOR, "HAMLET", "DUEL", "BEN", granted_at="2026-09-22T10:00")
    assert (
        choreo.set_sequence_status(conn, ACTOR, "HAMLET", "DUEL", "active", as_of="2026-09-22")[
            "status"
        ]
        == "active"
    )


def test_check_pass_fail_and_clearance(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    active_duel(conn)
    report = choreo.clearance_report(conn, performance_id)
    assert report["all_cleared"] is False
    assert "no check recorded" in report["sequences"][0]["blockers"][0]
    check = choreo.schedule_check(
        conn,
        ACTOR,
        "HAMLET",
        "DUEL",
        scheduled_for="2026-10-01T18:00",
        performance_id=performance_id,
    )
    with pytest.raises(StateError) as exc:
        choreo.record_check(
            conn,
            ACTOR,
            int(check["id"]),
            result="passed",
            checked_by_code="ALICE",
            checked_at="2026-10-01T18:05",
        )
    assert exc.value.code == "checker_is_participant"
    choreo.record_check(
        conn,
        ACTOR,
        int(check["id"]),
        result="passed",
        checked_by_code="CARA",
        checked_at="2026-10-01T18:05",
    )
    report = choreo.clearance_report(conn, performance_id)
    assert report["all_cleared"] is True
    assert report["cleared"] == 1
    with pytest.raises(StateError):
        choreo.record_check(
            conn,
            ACTOR,
            int(check["id"]),
            result="failed",
            checked_by_code="CARA",
            checked_at="2026-10-01T18:10",
        )


def test_failed_check_suspends_and_stale_check_blocks(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    active_duel(conn)
    check = choreo.schedule_check(conn, ACTOR, "HAMLET", "DUEL", scheduled_for="2026-09-20T18:00")
    choreo.record_check(
        conn,
        ACTOR,
        int(check["id"]),
        result="failed",
        checked_by_code="CARA",
        checked_at="2026-09-20T18:05",
    )
    assert choreo.get_sequence(conn, "HAMLET", "DUEL")["status"] == "suspended"
    choreo.set_sequence_status(conn, ACTOR, "HAMLET", "DUEL", "active", as_of="2026-09-21")
    report = choreo.clearance_report(conn, performance_id)
    blockers = report["sequences"][0]["blockers"]
    assert any("outside the 7-day window" in b for b in blockers)


def test_check_after_curtain_refused(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    active_duel(conn)
    with pytest.raises(ValidationError) as exc:
        choreo.schedule_check(
            conn,
            ACTOR,
            "HAMLET",
            "DUEL",
            scheduled_for="2026-10-01T20:00",
            performance_id=performance_id,
        )
    assert exc.value.code == "check_after_curtain"


def test_major_incident_suspends_and_blocks(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    active_duel(conn)
    check = choreo.schedule_check(
        conn,
        ACTOR,
        "HAMLET",
        "DUEL",
        scheduled_for="2026-10-01T18:00",
        performance_id=performance_id,
    )
    choreo.record_check(
        conn,
        ACTOR,
        int(check["id"]),
        result="passed",
        checked_by_code="CARA",
        checked_at="2026-10-01T18:05",
    )
    minor = choreo.log_incident(
        conn,
        ACTOR,
        "HAMLET",
        "DUEL",
        occurred_at="2026-10-01T18:20",
        severity="minor",
        description="Prop sword bent",
        performance_id=performance_id,
    )
    assert choreo.get_sequence(conn, "HAMLET", "DUEL")["status"] == "active"
    major = choreo.log_incident(
        conn,
        ACTOR,
        "HAMLET",
        "DUEL",
        occurred_at="2026-10-01T18:25",
        severity="major",
        description="Contact to the head",
        performance_id=performance_id,
    )
    assert choreo.get_sequence(conn, "HAMLET", "DUEL")["status"] == "suspended"
    choreo.set_sequence_status(conn, ACTOR, "HAMLET", "DUEL", "active", as_of="2026-10-01")
    report = choreo.clearance_report(conn, performance_id)
    assert any("open major incident" in b for b in report["sequences"][0]["blockers"])
    choreo.close_incident(conn, ACTOR, int(major["id"]), resolution="Re-choreographed")
    choreo.close_incident(conn, ACTOR, int(minor["id"]), resolution="Prop replaced")
    assert choreo.clearance_report(conn, performance_id)["all_cleared"] is True
    with pytest.raises(StateError):
        choreo.close_incident(conn, ACTOR, int(major["id"]), resolution="Again")


def test_remove_participant_suspends_below_strength(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, _ = house
    active_duel(conn)
    result = choreo.remove_participant(conn, ACTOR, "HAMLET", "DUEL", "BEN")
    assert result["status"] == "suspended"
    with pytest.raises(NotFoundError):
        choreo.remove_participant(conn, ACTOR, "HAMLET", "DUEL", "BEN")


def test_production_report(house: tuple[sqlite3.Connection, int]) -> None:
    conn, _ = house
    duel(conn)
    report = choreo.production_report(conn, "HAMLET")
    assert report["sequences"] == 1
    assert report["by_status"] == {"draft": 1}
    assert len(report["consent_gaps"]) == 2
    assert productions.get_production(conn, "HAMLET")["code"] == "HAMLET"


def test_migration_from_schema_32(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 32:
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
        assert current_version(conn) == SCHEMA_VERSION >= 33
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "choreo_coordinators",
            "choreo_sequences",
            "choreo_participants",
            "choreo_consents",
            "choreo_checks",
            "choreo_incidents",
        } <= tables
    finally:
        conn.close()


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "10") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("ticketclass", "add", "HAMLET", "STANDARD", "Standard", "50") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    assert run("performance", "status", "1", "on_sale") == 0
    for code in ("ALICE", "BEN", "CARA"):
        assert run("person", "add", code, code.title(), f"{code.lower()}@example.com") == 0
        assert (
            run(
                "contract",
                "add",
                code,
                "HAMLET",
                "cast",
                "2026-09-01",
                "2026-12-31",
                "--weekly-fee",
                "500",
            )
            == 0
        )
    for contract_id in ("1", "2", "3"):
        assert run("contract", "status", contract_id, "offered") == 0
        assert run("contract", "status", contract_id, "signed") == 0
    capsys.readouterr()
    assert (
        run(
            "choreo",
            "certify",
            "CARA",
            "fight",
            "2026-01-01",
            "2027-01-01",
            "--body",
            "Fight Guild",
        )
        == 0
    )
    assert run("choreo", "coordinators", "--kind", "fight") == 0
    assert (
        run(
            "choreo",
            "add",
            "HAMLET",
            "DUEL",
            "Act 5 duel",
            "--kind",
            "fight",
            "--risk",
            "high",
            "--coordinator",
            "CARA",
        )
        == 0
    )
    assert run("choreo", "participant", "HAMLET", "DUEL", "ALICE") == 0
    assert run("choreo", "participant", "HAMLET", "DUEL", "BEN") == 0
    assert run("choreo", "status", "HAMLET", "DUEL", "active", "--as-of", "2026-09-15") == 1
    assert run("choreo", "consent", "HAMLET", "DUEL", "ALICE", "--granted-at", GRANT) == 0
    assert run("choreo", "consent", "HAMLET", "DUEL", "BEN", "--granted-at", GRANT) == 0
    assert run("choreo", "status", "HAMLET", "DUEL", "active", "--as-of", "2026-09-15") == 0
    assert run("choreo", "show", "HAMLET", "DUEL") == 0
    assert run("choreo", "list", "HAMLET") == 0
    assert (
        run(
            "choreo",
            "check",
            "HAMLET",
            "DUEL",
            "--scheduled-for",
            "2026-10-01T18:00",
            "--performance-id",
            "1",
        )
        == 0
    )
    assert run("choreo", "checks", "--production", "HAMLET") == 0
    assert (
        run(
            "choreo",
            "check-record",
            "1",
            "passed",
            "--checked-by",
            "CARA",
            "--checked-at",
            "2026-10-01T18:05",
        )
        == 0
    )
    capsys.readouterr()
    assert run("--json", "choreo", "clearance", "1") == 0
    assert '"all_cleared": true' in capsys.readouterr().out
    assert (
        run(
            "choreo", "incident", "HAMLET", "DUEL", "Prop bent", "--occurred-at", "2026-10-01T18:20"
        )
        == 0
    )
    assert run("choreo", "incidents", "--production", "HAMLET") == 0
    assert run("choreo", "incident-close", "1", "Prop replaced") == 0
    assert run("choreo", "report", "HAMLET") == 0
    assert (
        run("choreo", "withdraw", "HAMLET", "DUEL", "BEN", "--withdrawn-at", "2026-10-01T22:00")
        == 0
    )
    assert (
        run("choreo", "check", "HAMLET", "DUEL", "--scheduled-for", "2026-10-01T23:00") == 1
    )  # consent withdrawn
    assert run("choreo", "remove", "HAMLET", "DUEL", "BEN") == 0
    assert run("choreo", "coordinator", "HAMLET", "DUEL") == 0
    assert run("choreo", "status", "HAMLET", "DUEL", "retired") == 0
