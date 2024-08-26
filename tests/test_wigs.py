"""Wig & makeup: pieces, assignments, designs, stock, patch tests, care."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import people, productions, wigs
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    people.add_person(
        conn,
        ACTOR,
        code="ada",
        name="Ada Actor",
        email="ada@example.com",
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
    wigs.add_piece(
        conn,
        ACTOR,
        code="wig1",
        kind="wig",
        name="Grey lacefront",
        base_material="human_hair",
        colour="grey",
        production_code="HAMLET",
        purchase_cents=120_000,
        hire_fee_cents_per_week=5_000,
        acquired_on="2026-01-05",
        lifespan_uses=20,
        cleaning_interval_uses=3,
    )
    return conn


def assign(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "person_code": "ADA",
        "production_code": "HAMLET",
        "role_name": "Hamlet",
        "starts_on": "2026-08-01",
        "ends_on": "2026-08-20",
    }
    values.update(overrides)
    return wigs.assign_piece(conn, ACTOR, "WIG1", **values)  # type: ignore[arg-type]


def test_piece_registration_rules(house: sqlite3.Connection) -> None:
    piece = wigs.get_piece(house, "WIG1")
    assert piece["status"] == "in_stock"
    assert piece["uses_remaining"] == 20
    assert piece["clean_due"] is False
    with pytest.raises(ConflictError):
        wigs.add_piece(
            house,
            ACTOR,
            code="wig1",
            kind="wig",
            name="dup",
            base_material="synthetic",
            acquired_on="2026-01-01",
        )
    with pytest.raises(ValidationError):  # cleaning interval beyond lifespan
        wigs.add_piece(
            house,
            ACTOR,
            code="wig2",
            kind="wig",
            name="x",
            base_material="synthetic",
            acquired_on="2026-01-01",
            lifespan_uses=5,
            cleaning_interval_uses=9,
        )
    with pytest.raises(NotFoundError):
        wigs.get_piece(house, "ZZ")
    assert len(wigs.list_pieces(house, kind="wig")) == 1
    assert len(wigs.list_pieces(house, production_code="HAMLET")) == 1
    with pytest.raises(StateError):  # assigned only via assignment
        wigs.set_piece_status(house, ACTOR, "WIG1", "in_use")


def test_assignment_fitting_activation_return(house: sqlite3.Connection) -> None:
    assignment = assign(house)
    assert assignment["status"] == "reserved"
    assert wigs.get_piece(house, "WIG1")["status"] == "fitting"
    with pytest.raises(ConflictError):  # piece double-booked
        assign(house, person_code="BEN", role_name="Ghost")
    with pytest.raises(StateError):  # not fitted yet
        wigs.activate_assignment(house, ACTOR, assignment["id"])
    with pytest.raises(ValidationError):  # implausible head size
        wigs.record_fitting(
            house,
            ACTOR,
            assignment["id"],
            fitted_on="2026-07-30",
            head_circumference_mm=100,
        )
    fitted = wigs.record_fitting(
        house,
        ACTOR,
        assignment["id"],
        fitted_on="2026-07-30",
        head_circumference_mm=570,
        notes="snug at nape",
    )
    assert fitted["status"] == "fitted"
    active = wigs.activate_assignment(house, ACTOR, assignment["id"])
    assert active["status"] == "active"
    assert wigs.get_piece(house, "WIG1")["status"] == "in_use"
    with pytest.raises(StateError):  # cannot retire while live
        wigs.set_piece_status(house, ACTOR, "WIG1", "retired")
    returned = wigs.return_piece(house, ACTOR, assignment["id"], returned_on="2026-08-20", uses=3)
    # 20 days = 3 started weeks at $50.
    assert returned["hire_weeks"] == 3
    assert returned["hire_fee_cents"] == 15_000
    assert returned["piece_status"] == "cleaning"  # interval of 3 reached
    piece = wigs.get_piece(house, "WIG1")
    assert piece["uses_count"] == 3
    assert piece["clean_due"] is True


def test_cleaning_gate_and_care_cycle(house: sqlite3.Connection) -> None:
    assignment = assign(house)
    wigs.record_fitting(
        house, ACTOR, assignment["id"], fitted_on="2026-07-30", head_circumference_mm=570
    )
    wigs.activate_assignment(house, ACTOR, assignment["id"])
    wigs.return_piece(house, ACTOR, assignment["id"], returned_on="2026-08-05", uses=3)
    assert wigs.get_piece(house, "WIG1")["status"] == "cleaning"
    with pytest.raises(StateError):  # in cleaning, cannot assign
        assign(house, starts_on="2026-09-01", ends_on="2026-09-10")
    job = wigs.schedule_care(
        house,
        ACTOR,
        "WIG1",
        kind="clean",
        due_on="2026-08-07",
        vendor="Wig Room",
        cost_cents=4_500,
    )
    with pytest.raises(ConflictError):
        wigs.schedule_care(house, ACTOR, "WIG1", kind="clean", due_on="2026-08-08")
    done = wigs.complete_care(house, ACTOR, job["id"], done_on="2026-08-07")
    assert done["status"] == "done"
    piece = wigs.get_piece(house, "WIG1")
    assert piece["status"] == "in_stock"
    assert piece["uses_since_clean"] == 0
    assert piece["last_cleaned_on"] == "2026-08-07"
    again = assign(house, starts_on="2026-09-01", ends_on="2026-09-10")
    assert again["status"] == "reserved"
    cancelled = wigs.cancel_assignment(house, ACTOR, again["id"])
    assert cancelled["status"] == "cancelled"
    assert wigs.get_piece(house, "WIG1")["status"] == "in_stock"


def test_person_cannot_wear_two_pieces(house: sqlite3.Connection) -> None:
    wigs.add_piece(
        house,
        ACTOR,
        code="beard1",
        kind="facial_hair",
        name="Beard",
        base_material="blend",
        acquired_on="2026-01-05",
    )
    assign(house)
    with pytest.raises(ConflictError):
        wigs.assign_piece(
            house,
            ACTOR,
            "BEARD1",
            person_code="ADA",
            production_code="HAMLET",
            role_name="Hamlet",
            starts_on="2026-08-05",
            ends_on="2026-08-06",
        )


def test_worn_out_and_repair_extension(house: sqlite3.Connection) -> None:
    wigs.add_piece(
        house,
        ACTOR,
        code="old1",
        kind="wig",
        name="Old wig",
        base_material="synthetic",
        acquired_on="2025-01-01",
        lifespan_uses=2,
        cleaning_interval_uses=2,
    )
    a = wigs.assign_piece(
        house,
        ACTOR,
        "OLD1",
        person_code="BEN",
        production_code="HAMLET",
        role_name="Ghost",
        starts_on="2026-08-01",
        ends_on="2026-08-03",
    )
    wigs.record_fitting(house, ACTOR, a["id"], fitted_on="2026-07-31", head_circumference_mm=560)
    wigs.activate_assignment(house, ACTOR, a["id"])
    wigs.return_piece(house, ACTOR, a["id"], returned_on="2026-08-03", uses=2)
    assert wigs.get_piece(house, "OLD1")["uses_remaining"] == 0
    clean = wigs.schedule_care(house, ACTOR, "OLD1", kind="clean", due_on="2026-08-04")
    wigs.complete_care(house, ACTOR, clean["id"], done_on="2026-08-04")
    with pytest.raises(StateError):  # lifespan reached
        wigs.assign_piece(
            house,
            ACTOR,
            "OLD1",
            person_code="BEN",
            production_code="HAMLET",
            role_name="Ghost",
            starts_on="2026-09-01",
            ends_on="2026-09-02",
        )
    repair = wigs.schedule_care(house, ACTOR, "OLD1", kind="repair", due_on="2026-08-10")
    with pytest.raises(StateError):  # already done
        wigs.complete_care(
            house, ACTOR, clean["id"], done_on="2026-08-05", lifespan_extension_uses=5
        )
    wigs.complete_care(house, ACTOR, repair["id"], done_on="2026-08-10", lifespan_extension_uses=10)
    assert wigs.get_piece(house, "OLD1")["uses_remaining"] == 10


def test_design_approval_separation(house: sqlite3.Connection) -> None:
    design = wigs.add_design(
        house,
        ACTOR,
        production_code="HAMLET",
        person_code="ADA",
        role_name="Hamlet",
        designer="Mia Makeup",
        application_minutes=45,
        allergen_notes="latex adhesive",
        products="spirit gum, grey powder",
    )
    assert design["status"] == "draft"
    with pytest.raises(ConflictError):  # one live design per role
        wigs.add_design(
            house,
            ACTOR,
            production_code="HAMLET",
            person_code="ADA",
            role_name="Hamlet",
            designer="Other",
            application_minutes=30,
        )
    with pytest.raises(StateError):  # designer cannot self-approve
        wigs.decide_design(house, ACTOR, design["id"], approve=True, decided_by="Mia Makeup")
    approved = wigs.decide_design(
        house, ACTOR, design["id"], approve=True, decided_by="Head of Dept"
    )
    assert approved["status"] == "approved"
    archived = wigs.archive_design(house, ACTOR, design["id"])
    assert archived["status"] == "archived"
    assert len(wigs.list_designs(house, production_code="HAMLET")) == 1


def test_stock_patch_test_and_expiry_gates(house: sqlite3.Connection) -> None:
    wigs.add_stock(
        house,
        ACTOR,
        code="gum",
        product="Spirit gum",
        category="adhesive",
        unit_cost_cents=900,
        reorder_level=2,
        expiry_on="2026-12-31",
        requires_patch_test=True,
        allergen_flags="rosin",
    )
    wigs.move_stock(house, ACTOR, "GUM", kind="restock", units=5, moved_on="2026-07-01")
    assert wigs.get_stock(house, "GUM")["quantity_units"] == 5
    with pytest.raises(ValidationError):  # patch-tested stock needs a person
        wigs.move_stock(house, ACTOR, "GUM", kind="issue", units=1, moved_on="2026-07-02")
    with pytest.raises(StateError):  # no patch test on record
        wigs.move_stock(
            house,
            ACTOR,
            "GUM",
            kind="issue",
            units=1,
            moved_on="2026-07-02",
            person_code="ADA",
        )
    failed = wigs.record_patch_test(
        house,
        ACTOR,
        "GUM",
        person_code="ADA",
        tested_on="2026-07-02",
        result="fail",
        tested_by="Mia",
    )
    assert failed["result"] == "fail"
    with pytest.raises(StateError):
        wigs.move_stock(
            house,
            ACTOR,
            "GUM",
            kind="issue",
            units=1,
            moved_on="2026-07-03",
            person_code="ADA",
        )
    passed = wigs.record_patch_test(
        house,
        ACTOR,
        "GUM",
        person_code="BEN",
        tested_on="2026-07-02",
        result="pass",
        tested_by="Mia",
    )
    assert passed["valid_until"] == "2026-12-29"
    issued = wigs.move_stock(
        house,
        ACTOR,
        "GUM",
        kind="issue",
        units=2,
        moved_on="2026-07-03",
        person_code="BEN",
        production_code="HAMLET",
    )
    assert issued["quantity_units"] == 3
    assert issued["value_cents"] == 1800
    with pytest.raises(StateError):  # patch test expired by then
        wigs.move_stock(
            house,
            ACTOR,
            "GUM",
            kind="issue",
            units=1,
            moved_on="2027-01-15",
            person_code="BEN",
        )
    with pytest.raises(ConflictError):  # more than the shelf holds
        wigs.move_stock(
            house,
            ACTOR,
            "GUM",
            kind="issue",
            units=99,
            moved_on="2026-07-04",
            person_code="BEN",
        )
    wasted = wigs.move_stock(house, ACTOR, "GUM", kind="waste", units=3, moved_on="2027-01-02")
    assert wasted["quantity_units"] == 0
    assert wigs.get_stock(house, "GUM")["low_stock"] is True
    assert len(wigs.list_movements(house, stock_code="GUM")) == 3


def test_expired_stock_cannot_issue(house: sqlite3.Connection) -> None:
    wigs.add_stock(
        house,
        ACTOR,
        code="paint",
        product="Cake paint",
        category="paint",
        expiry_on="2026-06-30",
    )
    wigs.move_stock(house, ACTOR, "PAINT", kind="restock", units=2, moved_on="2026-06-01")
    with pytest.raises(StateError):
        wigs.move_stock(house, ACTOR, "PAINT", kind="issue", units=1, moved_on="2026-07-01")


def test_reports(house: sqlite3.Connection) -> None:
    assignment = assign(house)
    readiness = wigs.readiness_report(house, "HAMLET")
    assert readiness["ready"] is False
    assert readiness["unfitted"] == 1
    assert readiness["performers_without_approved_design"] == ["ADA"]
    wigs.record_fitting(
        house, ACTOR, assignment["id"], fitted_on="2026-07-30", head_circumference_mm=570
    )
    design = wigs.add_design(
        house,
        ACTOR,
        production_code="HAMLET",
        person_code="ADA",
        role_name="Hamlet",
        designer="Mia",
        application_minutes=45,
    )
    wigs.decide_design(house, ACTOR, design["id"], approve=True, decided_by="Head")
    readiness = wigs.readiness_report(house, "HAMLET")
    assert readiness["ready"] is True
    assert readiness["total_application_minutes"] == 45
    hygiene = wigs.hygiene_report(house, as_of="2026-08-01")
    assert hygiene["clean_due_count"] == 0
    money = wigs.money_report(house)
    assert money["purchase_cents"] == 120_000
    assert money["pieces"] == 1


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("init") == 0
    assert (
        run(
            "person",
            "add",
            "ada",
            "Ada Actor",
            "ada@example.com",
            "--discipline",
            "actor",
        )
        == 0
    )
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert (
        run(
            "wig",
            "piece-add",
            "wig1",
            "wig",
            "Grey lacefront",
            "human_hair",
            "2026-01-05",
            "--production",
            "HAMLET",
            "--purchase",
            "1200",
            "--hire-per-week",
            "50",
            "--lifespan-uses",
            "20",
            "--cleaning-interval",
            "3",
        )
        == 0
    )
    assert (
        run(
            "wig",
            "assign",
            "WIG1",
            "ADA",
            "HAMLET",
            "Hamlet",
            "2026-08-01",
            "2026-08-20",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "Assignment 1" in out
    assert run("wig", "fitting", "1", "2026-07-30", "570") == 0
    assert run("wig", "activate", "1") == 0
    assert run("wig", "pieces") == 0
    assert run("wig", "return", "1", "2026-08-20", "--uses", "3") == 0
    assert run("wig", "hygiene", "2026-08-21") == 1  # clean due
    assert run("wig", "money") == 0
    assert run("wig", "readiness", "HAMLET") == 0


def test_migration_from_previous_schema(tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 63
    assert [n for n, _ in MIGRATIONS] == sorted(n for n, _ in MIGRATIONS)
    conn = connect(tmp_path / "fresh.db")
    try:
        assert current_version(conn) == SCHEMA_VERSION
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "wig_pieces",
            "wig_assignments",
            "makeup_designs",
            "makeup_stock",
            "makeup_patch_tests",
            "makeup_movements",
            "wig_care_jobs",
        } <= tables
    finally:
        conn.close()


def test_export_includes_wig_tables(house: sqlite3.Connection, tmp_path: Path) -> None:
    from cuelight import portability

    assign(house)
    target = tmp_path / "export.json"
    result = portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert result["counts"]["wig_pieces"] == 1
    assert payload["tables"]["wig_assignments"][0]["role_name"] == "Hamlet"
