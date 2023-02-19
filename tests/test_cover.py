"""Cover: absences, eligibility, notice/cap rules, fees and reports."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, cover, people, productions
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house

EARLY = "2026-09-30T10:00"  # >12h before the 2022-10-01T19:30 curtain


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


def cast(conn: sqlite3.Connection, role: str, person: str, kind: str) -> None:
    offer = people.offer_casting(
        conn,
        ACTOR,
        production_code="HAMLET",
        role_code=role,
        person_code=person,
        kind=kind,
    )
    people.set_casting_status(conn, ACTOR, int(offer["id"]), "confirmed")


@pytest.fixture
def house(conn: sqlite3.Connection) -> tuple[sqlite3.Connection, int]:
    make_house(conn)
    performance_id = add_performance(conn)  # 2022-10-01T19:30
    boxoffice.set_performance_status(conn, ACTOR, performance_id, "on_sale")
    productions.add_role(
        conn, ACTOR, "HAMLET", code="hamlet", name="Hamlet", understudy_required=True
    )
    productions.add_role(
        conn, ACTOR, "HAMLET", code="ophelia", name="Ophelia", understudy_required=True
    )
    productions.add_role(conn, ACTOR, "HAMLET", code="ensemble", name="Ensemble", is_ensemble=True)
    for code in ("alice", "ben", "cara", "dan", "erin"):
        add_person(conn, code)
    add_person(conn, "fred", contract=False)
    cast(conn, "HAMLET", "ALICE", "principal")
    cast(conn, "HAMLET", "BEN", "understudy")
    cast(conn, "HAMLET", "DAN", "swing")
    cast(conn, "OPHELIA", "CARA", "principal")
    cast(conn, "OPHELIA", "ERIN", "understudy")
    cast(conn, "OPHELIA", "BEN", "understudy")
    cast(conn, "ENSEMBLE", "DAN", "principal")
    cover.set_terms(
        conn,
        ACTOR,
        "HAMLET",
        understudy_fee_cents=15_000,
        alternate_fee_cents=12_000,
        swing_fee_cents=10_000,
        emergency_fee_cents=20_000,
        notice_hours=12,
        max_covers_per_week=2,
    )
    return conn, performance_id


def absence(conn: sqlite3.Connection, performance_id: int, role: str = "HAMLET") -> int:
    row = cover.report_absence(
        conn,
        ACTOR,
        performance_id=performance_id,
        role_code=role,
        reason="illness",
        reported_at=EARLY,
    )
    return int(row["id"])


def test_terms_set_update_and_missing(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    terms = cover.get_terms(conn, "HAMLET")
    assert terms["understudy_fee_cents"] == 15_000
    assert terms["notice_hours"] == 12
    updated = cover.set_terms(conn, ACTOR, "HAMLET", understudy_fee_cents=16_000, notice_hours=6)
    assert updated["understudy_fee_cents"] == 16_000
    assert updated["swing_fee_cents"] == 0  # renegotiation replaces the row
    with pytest.raises(ValidationError):
        cover.set_terms(conn, ACTOR, "HAMLET", notice_hours=-1)
    productions.add_production(conn, ACTOR, code="OTHELLO", title="Othello")
    with pytest.raises(NotFoundError):
        cover.get_terms(conn, "OTHELLO")
    assert performance_id == 1


def test_absence_reporting_rules(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    productions.add_role(conn, ACTOR, "HAMLET", code="ghost", name="Ghost")
    with pytest.raises(StateError):  # no principal to be absent
        cover.report_absence(
            conn,
            ACTOR,
            performance_id=performance_id,
            role_code="GHOST",
            reported_at=EARLY,
        )
    first = absence(conn, performance_id)
    row = cover.get_absence(conn, first)
    assert row["person_code"] == "ALICE"
    assert row["status"] == "reported"
    with pytest.raises(ConflictError):  # one live absence per role/night
        absence(conn, performance_id)
    cancelled = cover.set_absence_status(conn, ACTOR, first, "cancelled")
    assert cancelled["status"] == "cancelled"
    with pytest.raises(StateError):
        cover.set_absence_status(conn, ACTOR, first, "uncovered")
    second = absence(conn, performance_id)  # re-report after recovery
    uncovered = cover.set_absence_status(conn, ACTOR, second, "uncovered")
    assert uncovered["status"] == "uncovered"
    assert len(cover.list_absences(conn, performance_id=performance_id)) == 2
    assert len(cover.list_absences(conn, production_code="HAMLET", status="uncovered")) == 1
    with pytest.raises(NotFoundError):
        cover.get_absence(conn, 999)


def test_assign_confirm_perform_pay(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    absence_id = absence(conn, performance_id)
    assignment = cover.assign_cover(conn, ACTOR, absence_id, "BEN", assigned_at=EARLY)
    assert assignment["kind"] == "understudy"  # inferred from casting
    assert assignment["fee_cents"] == 15_000
    assert assignment["status"] == "assigned"
    with pytest.raises(StateError):  # fee only after performing
        cover.pay_cover(conn, ACTOR, int(assignment["id"]), paid_on="2026-10-02")
    with pytest.raises(StateError):  # curtain has not gone up
        cover.set_assignment_status(conn, ACTOR, int(assignment["id"]), "performed", now=EARLY)
    confirmed = cover.set_assignment_status(
        conn, ACTOR, int(assignment["id"]), "confirmed", now=EARLY
    )
    assert confirmed["confirmed_at"] == EARLY
    assert cover.get_absence(conn, absence_id)["status"] == "covered"
    board = cover.cover_board(conn, performance_id)
    hamlet = next(r for r in board["roles"] if r["role_code"] == "HAMLET")
    assert hamlet["on_tonight"] == "BEN"
    assert board["uncovered_roles"] == []
    performed = cover.set_assignment_status(
        conn, ACTOR, int(assignment["id"]), "performed", now="2026-10-01T22:00"
    )
    assert performed["status"] == "performed"
    with pytest.raises(ValidationError):  # paid before the show
        cover.pay_cover(conn, ACTOR, int(assignment["id"]), paid_on="2026-09-30")
    paid = cover.pay_cover(conn, ACTOR, int(assignment["id"]), paid_on="2026-10-03")
    assert paid["paid"] is True
    with pytest.raises(StateError):  # exactly once
        cover.pay_cover(conn, ACTOR, int(assignment["id"]), paid_on="2026-10-04")
    person = cover.person_report(conn, "BEN")
    assert person["performed"] == 1
    assert person["earned_cents"] == 15_000
    assert person["paid_cents"] == 15_000
    assert person["unpaid_cents"] == 0
    assert person["by_kind"] == {"understudy": 1}
    production = cover.production_report(conn, "HAMLET")
    assert production["absences"] == 1
    assert production["cover_rate_bp"] == 10_000
    assert production["by_reason"] == {"illness": 1}
    assert production["fees_unpaid_cents"] == 0


def test_eligibility_guards(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    absence_id = absence(conn, performance_id)
    with pytest.raises(ValidationError):  # self-cover
        cover.assign_cover(conn, ACTOR, absence_id, "ALICE", assigned_at=EARLY)
    with pytest.raises(StateError):  # fred is not cast as cover
        cover.assign_cover(conn, ACTOR, absence_id, "FRED", assigned_at=EARLY)
    with pytest.raises(StateError):  # nor in the company for emergency
        cover.assign_cover(conn, ACTOR, absence_id, "FRED", kind="emergency", assigned_at=EARLY)
    with pytest.raises(StateError):  # ben is understudy, not alternate
        cover.assign_cover(conn, ACTOR, absence_id, "BEN", kind="alternate", assigned_at=EARLY)
    with pytest.raises(StateError):  # cara principals Ophelia that night
        cover.assign_cover(conn, ACTOR, absence_id, "CARA", kind="emergency", assigned_at=EARLY)
    # Dan (ensemble principal, swing for Hamlet) can go on as swing.
    swing = cover.assign_cover(conn, ACTOR, absence_id, "DAN", assigned_at=EARLY)
    assert swing["kind"] == "swing"
    assert swing["fee_cents"] == 10_000


def test_emergency_cover_from_ensemble(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    absence_id = absence(conn, performance_id, "OPHELIA")
    # Dan has no Ophelia casting but is confirmed company (ensemble).
    assignment = cover.assign_cover(
        conn, ACTOR, absence_id, "DAN", kind="emergency", assigned_at=EARLY
    )
    assert assignment["fee_cents"] == 20_000
    assert assignment["emergency"] == 1


def test_cover_absent_and_already_covering(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    ensemble_absence = absence(conn, performance_id, "ENSEMBLE")  # Dan out
    hamlet_absence = absence(conn, performance_id)
    with pytest.raises(StateError):  # Dan cannot swing while absent himself
        cover.assign_cover(conn, ACTOR, hamlet_absence, "DAN", assigned_at=EARLY)
    cover.set_absence_status(conn, ACTOR, ensemble_absence, "cancelled")
    cover.assign_cover(conn, ACTOR, hamlet_absence, "BEN", assigned_at=EARLY)
    ophelia_absence = absence(conn, performance_id, "OPHELIA")
    with pytest.raises(ConflictError):  # Ben already covers Hamlet tonight
        cover.assign_cover(conn, ACTOR, ophelia_absence, "BEN", assigned_at=EARLY)
    board = cover.cover_board(conn, performance_id)
    assert board["uncovered_roles"] == ["OPHELIA"]


def test_unavailable_and_contract_guards(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    people.add_unavailability(
        conn,
        ACTOR,
        person_code="ERIN",
        starts_on="2026-10-01",
        ends_on="2026-10-01",
        reason="family",
    )
    ophelia_absence = absence(conn, performance_id, "OPHELIA")
    with pytest.raises(StateError):
        cover.assign_cover(conn, ACTOR, ophelia_absence, "ERIN", assigned_at=EARLY)
    # Gina understudies Hamlet but her cast contract ends Sep 30.
    people.add_person(
        conn,
        ACTOR,
        code="gina",
        name="Gina",
        email="gina@example.com",
        disciplines=("actor",),
    )
    contract = people.add_contract(
        conn,
        ACTOR,
        person_code="GINA",
        production_code="HAMLET",
        engagement="cast",
        starts_on="2026-09-01",
        ends_on="2026-09-30",
        weekly_fee_cents=40_000,
    )
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "offered")
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "signed")
    cast(conn, "HAMLET", "GINA", "understudy")
    hamlet_absence = absence(conn, performance_id)
    with pytest.raises(StateError):
        cover.assign_cover(conn, ACTOR, hamlet_absence, "GINA", assigned_at=EARLY)


def test_notice_window_and_emergency_flag(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    absence_id = absence(conn, performance_id)
    late = "2026-10-01T12:00"  # inside the 12h notice window
    with pytest.raises(StateError):
        cover.assign_cover(conn, ACTOR, absence_id, "BEN", assigned_at=late)
    assignment = cover.assign_cover(
        conn, ACTOR, absence_id, "BEN", assigned_at=late, emergency=True
    )
    assert assignment["emergency"] == 1
    assert assignment["fee_cents"] == 15_000  # kind fee, not emergency fee


def test_weekly_cover_cap(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    second = add_performance(conn, "2026-10-02T19:30")
    third = add_performance(conn, "2026-10-03T19:30")
    for perf in (second, third):
        boxoffice.set_performance_status(conn, ACTOR, perf, "on_sale")
    cover.assign_cover(conn, ACTOR, absence(conn, performance_id), "BEN", assigned_at=EARLY)
    cover.assign_cover(conn, ACTOR, absence(conn, second), "BEN", assigned_at="2026-10-01T10:00")
    third_absence = absence(conn, third)
    with pytest.raises(StateError):  # cap is 2 in seven days
        cover.assign_cover(conn, ACTOR, third_absence, "BEN", assigned_at="2026-10-02T10:00")
    # Dan is under the cap and can take the third night.
    assert (
        cover.assign_cover(conn, ACTOR, third_absence, "DAN", assigned_at="2026-10-02T10:00")[
            "kind"
        ]
        == "swing"
    )


def test_cancel_and_no_show_reopen_absence(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    absence_id = absence(conn, performance_id)
    first = cover.assign_cover(conn, ACTOR, absence_id, "BEN", assigned_at=EARLY)
    cover.set_assignment_status(conn, ACTOR, int(first["id"]), "confirmed", now=EARLY)
    with pytest.raises(StateError):  # cannot cancel absence under a cover
        cover.set_absence_status(conn, ACTOR, absence_id, "cancelled")
    cover.set_assignment_status(conn, ACTOR, int(first["id"]), "cancelled", now=EARLY)
    assert cover.get_absence(conn, absence_id)["status"] == "reported"
    second = cover.assign_cover(conn, ACTOR, absence_id, "DAN", assigned_at=EARLY)
    cover.set_assignment_status(conn, ACTOR, int(second["id"]), "confirmed", now=EARLY)
    cover.set_assignment_status(conn, ACTOR, int(second["id"]), "no_show", now="2026-10-01T19:00")
    assert cover.get_absence(conn, absence_id)["status"] == "reported"
    assert cover.person_report(conn, "DAN")["no_shows"] == 1
    with pytest.raises(StateError):  # terminal
        cover.set_assignment_status(conn, ACTOR, int(second["id"]), "confirmed", now=EARLY)
    assert len(cover.list_assignments(conn, performance_id=performance_id)) == 2
    assert len(cover.list_assignments(conn, person_code="BEN", status="cancelled")) == 1


def test_readiness_report(house: tuple[sqlite3.Connection, int]) -> None:
    conn, _performance_id = house
    report = cover.readiness_report(conn, "HAMLET")
    assert report["ready"] is True
    productions.add_role(
        conn, ACTOR, "HAMLET", code="horatio", name="Horatio", understudy_required=True
    )
    add_person(conn, "hank")
    cast(conn, "HORATIO", "HANK", "principal")
    report = cover.readiness_report(conn, "HAMLET")
    assert report["ready"] is False
    assert report["gaps"] == [{"role_code": "HORATIO", "gap": "no_cover_cast"}]
    productions.add_role(conn, ACTOR, "HAMLET", code="ghost", name="Ghost")
    report = cover.readiness_report(conn, "HAMLET")
    assert {"role_code": "GHOST", "gap": "no_principal"} in report["gaps"]


def test_fee_snapshot_survives_terms_change(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    assignment = cover.assign_cover(
        conn, ACTOR, absence(conn, performance_id), "BEN", assigned_at=EARLY
    )
    cover.set_terms(conn, ACTOR, "HAMLET", understudy_fee_cents=99_000)
    assert cover.get_assignment(conn, int(assignment["id"]))["fee_cents"] == 15_000


def test_migration_from_schema_30(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 30:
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
        assert current_version(conn) == SCHEMA_VERSION >= 31
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"cover_terms", "cover_absences", "cover_assignments"} <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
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
    assert run("role", "add", "HAMLET", "HAMLET", "Hamlet", "--understudy-required") == 0
    for code in ("ALICE", "BEN"):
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
    assert run("contract", "status", "1", "offered") == 0
    assert run("contract", "status", "1", "signed") == 0
    assert run("contract", "status", "2", "offered") == 0
    assert run("contract", "status", "2", "signed") == 0
    assert run("casting", "offer", "HAMLET", "HAMLET", "ALICE") == 0
    assert run("casting", "status", "1", "confirmed") == 0
    assert run("casting", "offer", "HAMLET", "HAMLET", "BEN", "--kind", "understudy") == 0
    assert run("casting", "status", "2", "confirmed") == 0
    assert (
        run(
            "cover",
            "terms-set",
            "HAMLET",
            "--understudy-fee",
            "150",
            "--notice-hours",
            "12",
            "--max-per-week",
            "2",
        )
        == 0
    )
    assert run("cover", "terms-show", "HAMLET") == 0
    assert run("cover", "report", "readiness", "HAMLET") == 0
    assert run("cover", "absence", "1", "HAMLET", "--reported-at", EARLY) == 0
    assert run("cover", "absence-list", "--performance-id", "1") == 0
    assert run("cover", "assign", "1", "BEN", "--assigned-at", EARLY) == 0
    assert run("cover", "status", "1", "confirmed", "--now", EARLY) == 0
    assert run("cover", "board", "1") == 0
    assert run("cover", "status", "1", "performed", "--now", "2026-10-01T22:00") == 0
    assert run("cover", "pay", "1", "2026-10-03") == 0
    assert run("cover", "assignments", "--person", "BEN") == 0
    assert run("cover", "report", "person", "BEN") == 0
    assert run("cover", "report", "production", "HAMLET") == 0
    out = capsys.readouterr().out
    assert "BEN" in out
    assert "$150.00" in out
