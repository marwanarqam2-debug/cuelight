"""Orchestra: chairs, deputies, roster fees, vacancies, music parts."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import orchestra, people
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house


def add_player(conn: sqlite3.Connection, code: str) -> None:
    people.add_person(
        conn,
        ACTOR,
        code=code,
        name=code.title(),
        email=f"{code.lower()}@example.com",
        disciplines=("musician",),
    )


@pytest.fixture
def pit(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    for code in ("FLUTE1", "FLUTE2", "DEP1", "CELLO1"):
        add_player(conn, code)
    orchestra.add_chair(
        conn,
        ACTOR,
        "HAMLET",
        instrument="flute",
        chair_no=1,
        is_principal=True,
        doubling="piccolo",
        fee_cents=18_000,
        rehearsal_fee_cents=9_000,
        doubling_fee_cents=2_500,
        cartage_cents=1_000,
    )
    orchestra.add_chair(conn, ACTOR, "HAMLET", instrument="flute", chair_no=2, fee_cents=15_000)
    orchestra.add_chair(
        conn,
        ACTOR,
        "HAMLET",
        instrument="cello",
        chair_no=1,
        is_principal=True,
        fee_cents=17_000,
        cartage_cents=3_000,
    )
    return conn


def seat_regulars(conn: sqlite3.Connection) -> None:
    orchestra.assign(conn, ACTOR, "HAMLET", "flute", 1, "FLUTE1", starts_on="2026-09-01")
    orchestra.assign(conn, ACTOR, "HAMLET", "flute", 2, "FLUTE2", starts_on="2026-09-01")
    orchestra.assign(conn, ACTOR, "HAMLET", "cello", 1, "CELLO1", starts_on="2026-09-01")


def test_chair_rules(pit: sqlite3.Connection) -> None:
    conn = pit
    chair = orchestra.get_chair(conn, "HAMLET", "Flute", 1)
    assert chair["is_principal"] is True
    assert chair["doubling"] == ["piccolo"]
    assert chair["performance_cost_cents"] == 21_500
    with pytest.raises(ConflictError):  # same chair twice
        orchestra.add_chair(conn, ACTOR, "HAMLET", instrument="flute", chair_no=1)
    with pytest.raises(ConflictError):  # second principal in the section
        orchestra.add_chair(
            conn, ACTOR, "HAMLET", instrument="flute", chair_no=3, is_principal=True
        )
    with pytest.raises(ValidationError):  # doubling on itself
        orchestra.add_chair(conn, ACTOR, "HAMLET", instrument="oboe", chair_no=1, doubling="oboe")
    with pytest.raises(NotFoundError):
        orchestra.get_chair(conn, "HAMLET", "oboe", 1)
    assert [c["instrument"] for c in orchestra.list_chairs(conn, "HAMLET")] == [
        "cello",
        "flute",
        "flute",
    ]
    cut = orchestra.set_chair_status(conn, ACTOR, "HAMLET", "flute", 2, "cut")
    assert cut["status"] == "cut"
    assert len(orchestra.list_chairs(conn, "HAMLET")) == 2
    assert len(orchestra.list_chairs(conn, "HAMLET", include_cut=True)) == 3
    with pytest.raises(StateError):  # cannot seat a cut chair
        orchestra.assign(conn, ACTOR, "HAMLET", "flute", 2, "FLUTE2", starts_on="2026-09-01")


def test_assignment_conflicts(pit: sqlite3.Connection) -> None:
    conn = pit
    first = orchestra.assign(conn, ACTOR, "HAMLET", "flute", 1, "FLUTE1", starts_on="2026-09-01")
    with pytest.raises(ConflictError):  # chair already has a regular
        orchestra.assign(conn, ACTOR, "HAMLET", "flute", 1, "DEP1", starts_on="2026-09-15")
    with pytest.raises(ConflictError):  # one pair of hands, one chair
        orchestra.assign(conn, ACTOR, "HAMLET", "flute", 2, "FLUTE1", starts_on="2026-09-15")
    # A deputy alongside the regular is fine, and a later regular is fine.
    orchestra.assign(
        conn,
        ACTOR,
        "HAMLET",
        "flute",
        1,
        "DEP1",
        kind="deputy",
        starts_on="2026-10-01",
        ends_on="2026-10-31",
    )
    orchestra.end_assignment(conn, ACTOR, int(first["id"]), ends_on="2026-11-30")
    orchestra.assign(conn, ACTOR, "HAMLET", "flute", 1, "FLUTE2", starts_on="2026-12-01")
    with pytest.raises(StateError):  # already ended
        orchestra.end_assignment(conn, ACTOR, int(first["id"]), ends_on="2026-12-01")
    with pytest.raises(ValidationError):  # inverted range
        orchestra.assign(
            conn,
            ACTOR,
            "HAMLET",
            "cello",
            1,
            "CELLO1",
            starts_on="2026-09-10",
            ends_on="2026-09-01",
        )
    rows = orchestra.list_assignments(conn, "HAMLET")
    assert len(rows) == 3


def test_roster_build_fees_and_vacancy(pit: sqlite3.Connection) -> None:
    conn = pit
    performance_id = add_performance(conn)  # 2022-10-01
    orchestra.assign(conn, ACTOR, "HAMLET", "flute", 1, "FLUTE1", starts_on="2026-09-01")
    orchestra.assign(
        conn, ACTOR, "HAMLET", "flute", 2, "DEP1", kind="deputy", starts_on="2026-09-01"
    )
    roster = orchestra.build_roster(conn, ACTOR, performance_id)
    assert roster["chairs"] == 3
    assert roster["filled"] == 2
    assert roster["vacant"] == 1  # cello nobody assigned
    lines = {(line["instrument"], line["chair_no"]): line for line in roster["lines"]}
    assert lines[("flute", 1)]["total_cents"] == 21_500
    assert lines[("flute", 1)]["kind"] == "regular"
    deputy = lines[("flute", 2)]
    assert deputy["kind"] == "deputy"
    assert deputy["deputy_premium_cents"] == 1_500  # 10% of 15000
    assert deputy["total_cents"] == 16_500
    assert lines[("cello", 1)]["kind"] == "vacant"
    assert lines[("cello", 1)]["total_cents"] == 0
    assert roster["total_cents"] == 38_000

    vacancies = orchestra.vacancy_report(conn)
    assert [(v["instrument"], v["chair_no"]) for v in vacancies] == [("cello", 1)]

    with pytest.raises(StateError):  # vacancies block confirming
        orchestra.set_roster_status(conn, ACTOR, performance_id, "confirmed")
    swapped = orchestra.swap_player(conn, ACTOR, performance_id, "cello", 1, "CELLO1")
    assert swapped["vacant"] == 0
    cello = next(line for line in swapped["lines"] if line["instrument"] == "cello")
    assert cello["total_cents"] == 17_000 + 3_000 + 1_700  # fee+cartage+10% premium
    with pytest.raises(ConflictError):  # already playing flute 1
        orchestra.swap_player(conn, ACTOR, performance_id, "cello", 1, "FLUTE1")

    confirmed = orchestra.set_roster_status(conn, ACTOR, performance_id, "confirmed")
    assert confirmed["status"] == "confirmed"
    with pytest.raises(StateError):  # locked once confirmed
        orchestra.build_roster(conn, ACTOR, performance_id)
    with pytest.raises(StateError):
        orchestra.swap_player(conn, ACTOR, performance_id, "cello", 1, "DEP1")
    with pytest.raises(StateError):  # no going back
        orchestra.set_roster_status(conn, ACTOR, performance_id, "draft")
    paid = orchestra.set_roster_status(conn, ACTOR, performance_id, "paid", on="2026-10-05")
    assert paid["status"] == "paid"
    assert paid["paid_at"] == "2026-10-05"


def test_roster_rebuild_and_delete(pit: sqlite3.Connection) -> None:
    conn = pit
    performance_id = add_performance(conn)
    seat_regulars(conn)
    first = orchestra.build_roster(conn, ACTOR, performance_id)
    assert first["filled"] == 3
    assert first["total_cents"] == 21_500 + 15_000 + 20_000
    # Regular leaves before the performance; rebuild picks the vacancy up.
    assignment = next(
        row for row in orchestra.list_assignments(conn, "HAMLET") if row["person_code"] == "CELLO1"
    )
    orchestra.end_assignment(conn, ACTOR, int(assignment["id"]), ends_on="2026-09-20")
    rebuilt = orchestra.build_roster(conn, ACTOR, performance_id)
    assert rebuilt["vacant"] == 1
    confirmed = orchestra.set_roster_status(
        conn, ACTOR, performance_id, "confirmed", allow_vacant=True
    )
    assert confirmed["vacant"] == 1
    with pytest.raises(StateError):  # confirmed rosters are not discarded
        orchestra.delete_roster(conn, ACTOR, performance_id)

    other = add_performance(conn, "2026-10-02T19:30")
    orchestra.build_roster(conn, ACTOR, other)
    assert orchestra.delete_roster(conn, ACTOR, other)["deleted"] is True
    with pytest.raises(NotFoundError):
        orchestra.get_roster(conn, other)


def test_parts_lifecycle(pit: sqlite3.Connection) -> None:
    conn = pit
    part = orchestra.add_part(
        conn,
        ACTOR,
        "HAMLET",
        code="FL1",
        title="Flute 1 part",
        instrument="flute",
        copies=2,
        hire_fee_cents=12_000,
        replacement_cents=4_500,
    )
    assert part["available"] == 2
    with pytest.raises(ConflictError):
        orchestra.add_part(conn, ACTOR, "HAMLET", code="FL1", title="Again")
    first = orchestra.issue_part(
        conn,
        ACTOR,
        "HAMLET",
        "FL1",
        "FLUTE1",
        issued_on="2026-09-05",
        due_on="2026-11-01",
    )
    second = orchestra.issue_part(conn, ACTOR, "HAMLET", "FL1", "DEP1", issued_on="2026-09-06")
    assert second["available"] == 0
    with pytest.raises(StateError):  # no copies left
        orchestra.issue_part(conn, ACTOR, "HAMLET", "FL1", "FLUTE2", issued_on="2026-09-07")
    with pytest.raises(StateError):  # set cannot go back while copies are out
        orchestra.return_part_set(conn, ACTOR, "HAMLET", "FL1")

    out = orchestra.parts_out(conn, as_of="2026-11-15")
    assert len(out) == 2
    assert {row["person_code"]: row["overdue"] for row in out} == {
        "FLUTE1": True,
        "DEP1": False,
    }

    returned = orchestra.return_part(conn, ACTOR, int(first["issue_id"]), returned_on="2026-11-20")
    assert returned["available"] == 1
    lost = orchestra.lose_part(conn, ACTOR, int(second["issue_id"]), lost_on="2026-11-21")
    assert lost["charge_cents"] == 4_500
    assert lost["available"] == 1  # one back, one lost
    assert lost["charges_cents"] == 4_500
    with pytest.raises(StateError):  # already closed
        orchestra.return_part(conn, ACTOR, int(second["issue_id"]), returned_on="2026-11-22")

    closed = orchestra.return_part_set(conn, ACTOR, "HAMLET", "FL1")
    assert closed["status"] == "returned"
    with pytest.raises(StateError):
        orchestra.issue_part(conn, ACTOR, "HAMLET", "FL1", "FLUTE1", issued_on="2026-12-01")
    assert orchestra.parts_out(conn) == []


def test_reports(pit: sqlite3.Connection) -> None:
    conn = pit
    seat_regulars(conn)
    performance_id = add_performance(conn)
    orchestra.build_roster(conn, ACTOR, performance_id)
    orchestra.set_roster_status(conn, ACTOR, performance_id, "confirmed")
    orchestra.add_part(
        conn,
        ACTOR,
        "HAMLET",
        code="FL1",
        title="Flute 1",
        copies=1,
        hire_fee_cents=12_000,
        replacement_cents=4_500,
    )
    report = orchestra.production_report(conn, "HAMLET")
    assert report["chairs"] == 3
    assert report["sections"] == ["cello", "flute"]
    assert report["full_pit_cost_cents"] == 56_500
    assert report["roster_cost_by_status"] == {"confirmed": 56_500}
    assert report["parts_hire_cents"] == 12_000

    statement = orchestra.player_statement(conn, "FLUTE1")
    assert statement["performances"] == 1
    assert statement["earned_cents"] == 21_500
    assert statement["paid_cents"] == 0
    orchestra.set_roster_status(conn, ACTOR, performance_id, "paid")
    assert orchestra.player_statement(conn, "FLUTE1")["paid_cents"] == 21_500
    assert orchestra.vacancy_report(conn) == []


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "FLUTE1", "Flo Flute", "flo@example.com") == 0
    assert (
        run(
            "orchestra",
            "chair-add",
            "HAMLET",
            "flute",
            "1",
            "--principal",
            "--doubling",
            "piccolo",
            "--fee",
            "180",
            "--doubling-fee",
            "25",
            "--cartage",
            "10",
        )
        == 0
    )
    assert run("orchestra", "chair-list", "HAMLET") == 0
    assert run("orchestra", "assign", "HAMLET", "flute", "1", "FLUTE1", "2026-09-01") == 0
    assert run("orchestra", "assign-list", "HAMLET") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    out = capsys.readouterr().out
    performance_id = next(word.strip("#:") for word in out.split() if word.startswith("#"))
    assert run("orchestra", "roster-build", performance_id) == 0
    assert "pit cost $215.00" in capsys.readouterr().out
    assert run("orchestra", "roster-show", performance_id) == 0
    assert run("orchestra", "roster-status", performance_id, "confirmed") == 0
    assert run("orchestra", "roster-status", performance_id, "paid") == 0
    assert (
        run(
            "orchestra",
            "part-add",
            "HAMLET",
            "FL1",
            "Flute 1 part",
            "--copies",
            "1",
            "--hire-fee",
            "120",
            "--replacement",
            "45",
        )
        == 0
    )
    assert run("orchestra", "part-issue", "HAMLET", "FL1", "FLUTE1", "2026-09-05") == 0
    assert run("orchestra", "parts-out", "--as-of", "2026-09-10") == 0
    assert run("orchestra", "part-list", "HAMLET") == 0
    assert run("orchestra", "report", "production", "HAMLET") == 0
    assert run("orchestra", "report", "player", "FLUTE1") == 0
    assert "earned $215.00" in capsys.readouterr().out
    assert run("orchestra", "report", "vacancies") == 0
    assert run("orchestra", "report", "production") == 2
