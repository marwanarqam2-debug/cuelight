"""Scenic builds: capacity, task gates, sign-offs, moves, money."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import people, scenic
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    for code, name in (("sam", "Sam Carpenter"), ("pat", "Pat Painter"), ("ivy", "Ivy Inspector")):
        people.add_person(
            conn,
            ACTOR,
            code=code,
            name=name,
            email=f"{code}@example.com",
            disciplines=("technician",),
        )
    scenic.add_workshop(
        conn,
        ACTOR,
        venue_code="GRAND",
        code="carp",
        name="Carpentry Shop",
        kind="carpentry",
        bench_capacity=1,
    )
    scenic.add_workshop(
        conn,
        ACTOR,
        venue_code="GRAND",
        code="paint",
        name="Paint Shop",
        kind="paint",
        bench_capacity=2,
    )
    return conn


def make_element(conn: sqlite3.Connection, code: str = "wall1", **kwargs: object) -> dict:
    defaults: dict[str, object] = {
        "production_code": "HAMLET",
        "code": code,
        "name": f"Element {code}",
        "kind": "flat",
        "estimated_cents": 100_000,
    }
    defaults.update(kwargs)
    return scenic.add_element(conn, ACTOR, **defaults)  # type: ignore[arg-type]


def build_to_ready(conn: sqlite3.Connection, code: str = "wall1") -> None:
    scenic.set_element_status(conn, ACTOR, "HAMLET", code, status="in_build")
    task = scenic.add_task(
        conn,
        ACTOR,
        "HAMLET",
        code,
        kind="carpentry",
        title="Frame it",
        assignee_code="SAM",
        planned_minutes=480,
        due_on="2026-09-10",
    )
    scenic.set_task_status(conn, ACTOR, int(task["id"]), status="in_progress")
    scenic.set_task_status(
        conn,
        ACTOR,
        int(task["id"]),
        status="done",
        completed_on="2026-09-09",
        actual_minutes=450,
    )
    scenic.set_element_status(conn, ACTOR, "HAMLET", code, status="ready")


def test_workshop_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):
        scenic.add_workshop(
            house,
            ACTOR,
            venue_code="GRAND",
            code="carp",
            name="Again",
            kind="paint",
            bench_capacity=1,
        )
    with pytest.raises(ValidationError):
        scenic.add_workshop(
            house,
            ACTOR,
            venue_code="GRAND",
            code="x",
            name="X",
            kind="alchemy",
            bench_capacity=1,
        )
    with pytest.raises(NotFoundError):
        scenic.get_workshop(house, "GRAND", "nope")
    workshops = scenic.list_workshops(house, venue_code="GRAND")
    assert [w["code"] for w in workshops] == ["CARP", "PAINT"]
    assert workshops[0]["benches_free"] == 1
    scenic.set_workshop_status(house, ACTOR, "GRAND", "PAINT", status="maintenance")
    with pytest.raises(StateError):
        scenic.set_workshop_status(house, ACTOR, "GRAND", "PAINT", status="maintenance")
    scenic.set_workshop_status(house, ACTOR, "GRAND", "PAINT", status="active")


def test_element_registration_rules(house: sqlite3.Connection) -> None:
    element = make_element(house)
    assert element["status"] == "designed"
    assert element["required_signoffs"] == ["fire"]
    with pytest.raises(ConflictError):
        make_element(house)
    with pytest.raises(ValidationError):
        make_element(house, "cloud", kind="flown_piece")  # no weight recorded
    flown = make_element(house, "cloud", kind="flown_piece", weight_grams=42_000)
    assert flown["required_signoffs"] == ["fire", "rigging"]
    platform = make_element(house, "deck", kind="platform")
    assert platform["required_signoffs"] == ["fire", "structural"]
    with pytest.raises(NotFoundError):
        scenic.get_element(house, "HAMLET", "ghost")
    assert scenic.required_signoffs("staircase") == ("fire", "structural")


def test_workshop_capacity_blocks_second_build(house: sqlite3.Connection) -> None:
    make_element(house, "wall1")
    make_element(house, "wall2")
    scenic.assign_workshop(
        house, ACTOR, "HAMLET", "wall1", venue_code="GRAND", workshop_code="carp"
    )
    scenic.assign_workshop(
        house, ACTOR, "HAMLET", "wall2", venue_code="GRAND", workshop_code="carp"
    )
    scenic.set_element_status(house, ACTOR, "HAMLET", "wall1", status="in_build")
    with pytest.raises(ConflictError):
        scenic.set_element_status(house, ACTOR, "HAMLET", "wall2", status="in_build")
    # Painting still occupies the bench; ready frees it.
    scenic.set_element_status(house, ACTOR, "HAMLET", "wall1", status="painting")
    with pytest.raises(ConflictError):
        scenic.set_element_status(house, ACTOR, "HAMLET", "wall2", status="in_build")
    task = scenic.add_task(house, ACTOR, "HAMLET", "wall1", kind="paint", title="Prime")
    scenic.set_task_status(house, ACTOR, int(task["id"]), status="in_progress")
    scenic.set_task_status(house, ACTOR, int(task["id"]), status="done", completed_on="2026-09-09")
    scenic.set_element_status(house, ACTOR, "HAMLET", "wall1", status="ready")
    scenic.set_element_status(house, ACTOR, "HAMLET", "wall2", status="in_build")
    report = scenic.workshop_report(house, "GRAND")
    carp = report["workshops"][0]
    assert carp["in_shop"] == 1 and carp["benches_free"] == 0
    with pytest.raises(StateError):
        scenic.set_workshop_status(house, ACTOR, "GRAND", "CARP", status="closed")


def test_ready_requires_finished_tasks(house: sqlite3.Connection) -> None:
    make_element(house)
    scenic.set_element_status(house, ACTOR, "HAMLET", "wall1", status="in_build")
    with pytest.raises(StateError):
        scenic.set_element_status(house, ACTOR, "HAMLET", "wall1", status="ready")
    task = scenic.add_task(
        house,
        ACTOR,
        "HAMLET",
        "wall1",
        kind="carpentry",
        title="Frame",
        due_on="2026-09-01",
    )
    with pytest.raises(StateError):
        scenic.set_element_status(house, ACTOR, "HAMLET", "wall1", status="ready")
    overdue = scenic.list_tasks(house, production_code="HAMLET", overdue_as_of="2026-09-05")
    assert [t["id"] for t in overdue] == [task["id"]]
    with pytest.raises(ValidationError):
        scenic.set_task_status(house, ACTOR, int(task["id"]), status="blocked")
    scenic.set_task_status(
        house, ACTOR, int(task["id"]), status="blocked", notes="waiting on timber"
    )
    scenic.set_task_status(house, ACTOR, int(task["id"]), status="in_progress")
    with pytest.raises(ValidationError):
        scenic.set_task_status(house, ACTOR, int(task["id"]), status="done")
    scenic.set_task_status(house, ACTOR, int(task["id"]), status="done", completed_on="2026-09-04")
    with pytest.raises(StateError):
        scenic.set_task_status(house, ACTOR, int(task["id"]), status="cancelled")
    ready = scenic.set_element_status(house, ACTOR, "HAMLET", "wall1", status="ready")
    assert ready["tasks_done"] == ready["tasks"] == 1
    with pytest.raises(StateError):
        scenic.add_task(house, ACTOR, "HAMLET", "wall1", kind="paint", title="Late idea")
    with pytest.raises(StateError):
        scenic.set_element_status(house, ACTOR, "HAMLET", "wall1", status="installed")


def test_signoff_gate_and_fit_up(house: sqlite3.Connection) -> None:
    make_element(house, "deck", kind="platform", fire_rating="treated")
    build_to_ready(house, "deck")
    move = scenic.plan_move(
        house,
        ACTOR,
        "HAMLET",
        "deck",
        kind="fit_up",
        scheduled_at="2026-09-20T08:00",
        to_location="Main stage",
        crew_size=4,
    )
    with pytest.raises(ConflictError):
        scenic.plan_move(
            house, ACTOR, "HAMLET", "deck", kind="fit_up", scheduled_at="2026-09-21T08:00"
        )
    with pytest.raises(StateError):  # fire + structural both missing
        scenic.complete_move(house, ACTOR, int(move["id"]), completed_at="2026-09-20T12:00")
    scenic.add_signoff(
        house,
        ACTOR,
        "HAMLET",
        "deck",
        kind="fire",
        signer_code="IVY",
        result="pass",
        signed_on="2026-09-19",
        expires_on="2026-09-19",
    )
    with pytest.raises(StateError):  # fire expired, structural missing
        scenic.complete_move(house, ACTOR, int(move["id"]), completed_at="2026-09-20T12:00")
    scenic.add_signoff(
        house,
        ACTOR,
        "HAMLET",
        "deck",
        kind="fire",
        signer_code="IVY",
        result="pass",
        signed_on="2026-09-20",
        expires_on="2027-09-20",
    )
    scenic.add_signoff(
        house,
        ACTOR,
        "HAMLET",
        "deck",
        kind="structural",
        signer_code="IVY",
        result="fail",
        signed_on="2026-09-20",
        notes="brace missing",
    )
    gaps = scenic.signoff_gaps(house, scenic.get_element(house, "HAMLET", "deck"), on="2026-09-20")
    assert gaps == ["structural: failed"]
    scenic.add_signoff(
        house,
        ACTOR,
        "HAMLET",
        "deck",
        kind="structural",
        signer_code="IVY",
        result="pass",
        signed_on="2026-09-20",
    )
    done = scenic.complete_move(house, ACTOR, int(move["id"]), completed_at="2026-09-20T12:00")
    assert done["element_status"] == "installed"
    with pytest.raises(StateError):
        scenic.complete_move(house, ACTOR, int(move["id"]), completed_at="2026-09-20T13:00")
    with pytest.raises(StateError):
        scenic.add_signoff(
            house,
            ACTOR,
            "HAMLET",
            "deck",
            kind="fire",
            signer_code="IVY",
            result="pass",
            signed_on="2026-09-21",
        )


def test_certified_fire_rating_stands_in(house: sqlite3.Connection) -> None:
    make_element(house, "drape", kind="flat", fire_rating="certified")
    build_to_ready(house, "drape")
    report = scenic.readiness(house, "HAMLET", on="2026-09-20")
    assert report["ready_count"] == 1 and report["blocked_count"] == 0
    move = scenic.plan_move(
        house, ACTOR, "HAMLET", "drape", kind="fit_up", scheduled_at="2026-09-20T08:00"
    )
    scenic.complete_move(house, ACTOR, int(move["id"]), completed_at="2026-09-20T09:00")
    assert scenic.get_element(house, "HAMLET", "drape")["status"] == "installed"


def test_strike_store_and_dispose(house: sqlite3.Connection) -> None:
    make_element(house, "drape", fire_rating="certified")
    build_to_ready(house, "drape")
    with pytest.raises(StateError):
        scenic.plan_move(
            house, ACTOR, "HAMLET", "drape", kind="strike", scheduled_at="2026-11-01T09:00"
        )
    fit = scenic.plan_move(
        house, ACTOR, "HAMLET", "drape", kind="fit_up", scheduled_at="2026-09-20T08:00"
    )
    scenic.complete_move(house, ACTOR, int(fit["id"]), completed_at="2026-09-20T09:00")
    strike = scenic.plan_move(
        house, ACTOR, "HAMLET", "drape", kind="strike", scheduled_at="2026-11-01T09:00", crew_size=6
    )
    scenic.complete_move(house, ACTOR, int(strike["id"]), completed_at="2026-11-01T17:00")
    with pytest.raises(ValidationError):
        scenic.plan_move(
            house, ACTOR, "HAMLET", "drape", kind="store", scheduled_at="2026-11-02T09:00"
        )
    store = scenic.plan_move(
        house,
        ACTOR,
        "HAMLET",
        "drape",
        kind="store",
        scheduled_at="2026-11-02T09:00",
        to_location="Bay 4, rack B",
    )
    scenic.complete_move(house, ACTOR, int(store["id"]), completed_at="2026-11-02T11:00")
    stored = scenic.storage_report(house)
    assert stored[0]["storage_location"] == "Bay 4, rack B"
    # A stored element can come back for a revival, or be disposed of.
    scenic.set_element_status(house, ACTOR, "HAMLET", "drape", status="disposed")
    with pytest.raises(StateError):
        scenic.add_cost(
            house,
            ACTOR,
            "HAMLET",
            "drape",
            kind="transport",
            amount_cents=5_000,
            spent_on="2026-11-03",
        )
    assert scenic.storage_report(house) == []


def test_costs_and_production_report(house: sqlite3.Connection) -> None:
    make_element(house, "wall1", estimated_cents=100_000)
    make_element(house, "deck", kind="platform", estimated_cents=250_000)
    scenic.add_cost(
        house,
        ACTOR,
        "HAMLET",
        "wall1",
        kind="materials",
        amount_cents=61_250,
        spent_on="2026-09-02",
        reference="INV-1",
    )
    scenic.add_cost(
        house, ACTOR, "HAMLET", "wall1", kind="labour", amount_cents=40_000, spent_on="2026-09-05"
    )
    scenic.add_cost(
        house, ACTOR, "HAMLET", "deck", kind="materials", amount_cents=90_000, spent_on="2026-09-03"
    )
    with pytest.raises(ValidationError):
        scenic.add_cost(
            house, ACTOR, "HAMLET", "wall1", kind="materials", amount_cents=0, spent_on="2026-09-06"
        )
    element = scenic.get_element(house, "HAMLET", "wall1")
    assert element["actual_cents"] == 101_250
    assert element["variance_cents"] == -1_250
    report = scenic.production_report(house, "HAMLET", as_of="2026-09-10")
    assert report["estimated_cents"] == 350_000
    assert report["actual_cents"] == 191_250
    assert report["by_status"] == {"designed": 2}
    kinds = {row["kind"]: row["total_cents"] for row in report["costs_by_kind"]}
    assert kinds == {"labour": 40_000, "materials": 151_250}
    assert len(scenic.list_costs(house, production_code="HAMLET")) == 3
    assert len(scenic.list_elements(house, kind="platform")) == 1


def test_cancel_and_transfer(house: sqlite3.Connection) -> None:
    make_element(house, "drape", fire_rating="certified")
    build_to_ready(house, "drape")
    move = scenic.plan_move(
        house,
        ACTOR,
        "HAMLET",
        "drape",
        kind="transfer",
        scheduled_at="2026-09-19T08:00",
        to_location="Studio theatre",
    )
    with pytest.raises(StateError):
        scenic.set_element_status(house, ACTOR, "HAMLET", "drape", status="cancelled")
    scenic.cancel_move(house, ACTOR, int(move["id"]))
    with pytest.raises(StateError):
        scenic.cancel_move(house, ACTOR, int(move["id"]))
    scenic.set_element_status(house, ACTOR, "HAMLET", "drape", status="cancelled")
    moves = scenic.list_moves(house, production_code="HAMLET", status="cancelled")
    assert len(moves) == 1


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "IVY", "Ivy Inspector", "ivy@example.com") == 0
    assert run("scenic", "workshop-add", "GRAND", "CARP", "Carpentry", "carpentry", "2") == 0
    assert run("scenic", "workshop-list", "--venue", "GRAND") == 0
    assert (
        run(
            "scenic",
            "element-add",
            "HAMLET",
            "DECK",
            "Main deck",
            "platform",
            "--estimate",
            "2500.00",
            "--fire-rating",
            "certified",
        )
        == 0
    )
    assert run("scenic", "element-workshop", "HAMLET", "DECK", "GRAND", "CARP") == 0
    assert run("scenic", "element-status", "HAMLET", "DECK", "in_build") == 0
    assert (
        run(
            "scenic",
            "task-add",
            "HAMLET",
            "DECK",
            "carpentry",
            "Frame the deck",
            "--due",
            "2026-09-10",
        )
        == 0
    )
    assert run("scenic", "task-start", "1") == 0
    assert run("scenic", "task-done", "1", "2026-09-09", "--actual-minutes", "450") == 0
    assert run("scenic", "element-status", "HAMLET", "DECK", "ready") == 0
    assert (
        run(
            "scenic",
            "cost-add",
            "HAMLET",
            "DECK",
            "materials",
            "900.50",
            "2026-09-03",
            "--reference",
            "INV-9",
        )
        == 0
    )
    assert run("scenic", "cost-list", "--production", "HAMLET") == 0
    assert (
        run("scenic", "signoff-add", "HAMLET", "DECK", "structural", "IVY", "pass", "2026-09-19")
        == 0
    )
    assert run("scenic", "readiness", "HAMLET", "2026-09-20") == 0
    assert "1 ready" in capsys.readouterr().out
    assert (
        run("scenic", "move-plan", "HAMLET", "DECK", "fit_up", "2026-09-20T08:00", "--crew", "4")
        == 0
    )
    assert run("scenic", "move-complete", "1", "2026-09-20T12:00") == 0
    assert run("scenic", "element-show", "HAMLET", "DECK") == 0
    assert run("scenic", "element-list", "--production", "HAMLET") == 0
    assert run("scenic", "task-list", "--production", "HAMLET") == 0
    assert run("scenic", "move-list", "--production", "HAMLET") == 0
    assert run("scenic", "report", "HAMLET", "2026-09-21") == 0
    assert run("scenic", "workshop-report", "GRAND") == 0
    assert run("scenic", "storage") == 0
    assert run("scenic", "workshop-status", "GRAND", "CARP", "maintenance") == 0


def test_migration_from_schema_42(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 42:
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
        assert current_version(conn) == SCHEMA_VERSION >= 43
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "scenic_workshops",
            "scenic_elements",
            "scenic_tasks",
            "scenic_costs",
            "scenic_signoffs",
            "scenic_moves",
        } <= tables
    finally:
        conn.close()
