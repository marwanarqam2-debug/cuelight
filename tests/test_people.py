"""People, contract, casting and availability rules."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import people, productions
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


def make_company(conn: sqlite3.Connection) -> None:
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet")
    productions.add_production(conn, ACTOR, code="cabaret", title="Cabaret")
    productions.add_role(
        conn, ACTOR, "HAMLET", code="hamlet", name="Hamlet", understudy_required=True
    )
    productions.add_role(conn, ACTOR, "HAMLET", code="ophelia", name="Ophelia")
    productions.add_role(
        conn, ACTOR, "HAMLET", code="courtiers", name="Courtiers", is_ensemble=True
    )
    people.add_person(
        conn,
        ACTOR,
        code="ada",
        name="Ada Actor",
        email="ada@example.com",
        disciplines=("actor",),
        union_member=True,
    )
    people.add_person(
        conn, ACTOR, code="ben", name="Ben Actor", email="ben@example.com", disciplines=("actor",)
    )
    people.add_person(
        conn,
        ACTOR,
        code="cy",
        name="Cy Actor",
        email="cy@example.com",
        disciplines=("actor", "musician"),
    )


def sign_cast_contract(
    conn: sqlite3.Connection,
    person: str,
    production: str = "HAMLET",
    exclusive: bool = False,
    starts: str = "2026-09-01",
    ends: str = "2026-11-30",
) -> int:
    contract = people.add_contract(
        conn,
        ACTOR,
        person_code=person,
        production_code=production,
        engagement="cast",
        starts_on=starts,
        ends_on=ends,
        weekly_fee_cents=90_000,
        per_performance_cents=12_500,
        exclusive=exclusive,
    )
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "offered")
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "signed")
    return int(contract["id"])


def test_person_uniqueness_and_disciplines(conn: sqlite3.Connection) -> None:
    make_company(conn)
    with pytest.raises(ConflictError):
        people.add_person(conn, ACTOR, code="ADA", name="Copy", email="other@example.com")
    with pytest.raises(ConflictError):
        people.add_person(conn, ACTOR, code="ada2", name="Copy", email="ada@example.com")
    with pytest.raises(ValidationError):
        people.add_person(
            conn, ACTOR, code="x", name="X", email="x@example.com", disciplines=("astronaut",)
        )
    actors = people.list_people(conn, discipline="actor")
    assert len(actors) == 3
    assert len(people.list_people(conn, discipline="musician")) == 1


def test_contract_lifecycle_and_fees(conn: sqlite3.Connection) -> None:
    make_company(conn)
    with pytest.raises(ValidationError):  # no fee at all
        people.add_contract(
            conn,
            ACTOR,
            person_code="ADA",
            production_code="HAMLET",
            engagement="cast",
            starts_on="2026-09-01",
            ends_on="2026-11-30",
        )
    contract = people.add_contract(
        conn,
        ACTOR,
        person_code="ADA",
        production_code="HAMLET",
        engagement="cast",
        starts_on="2026-09-01",
        ends_on="2026-11-30",
        weekly_fee_cents=90_000,
        per_performance_cents=12_500,
    )
    with pytest.raises(ConflictError):  # duplicate live engagement
        people.add_contract(
            conn,
            ACTOR,
            person_code="ADA",
            production_code="HAMLET",
            engagement="cast",
            starts_on="2026-09-01",
            ends_on="2026-11-30",
            weekly_fee_cents=1,
        )
    with pytest.raises(StateError):  # cannot sign a draft
        people.set_contract_status(conn, ACTOR, int(contract["id"]), "signed")
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "offered")
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "signed")
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "active")
    with pytest.raises(StateError):  # live contract blocks deactivation
        people.set_person_status(conn, ACTOR, "ADA", "inactive")
    done = people.set_contract_status(conn, ACTOR, int(contract["id"]), "completed")
    assert done["status"] == "completed"
    with pytest.raises(NotFoundError):
        people.set_contract_status(conn, ACTOR, 9999, "offered")


def test_contract_cost_estimate(conn: sqlite3.Connection) -> None:
    make_company(conn)
    contract_id = sign_cast_contract(conn, "ADA")
    contract = people.list_contracts(conn, person_code="ADA")[0]
    assert contract["id"] == contract_id
    estimate = people.contract_cost_estimate(contract, performances=20)
    # 2022-09-01..2026-11-30 inclusive = 91 days = 13 weeks exactly.
    assert estimate["days"] == 91
    assert estimate["weeks"] == 13
    assert estimate["weekly_total_cents"] == 13 * 90_000
    assert estimate["performance_total_cents"] == 20 * 12_500
    assert estimate["total_cents"] == 13 * 90_000 + 20 * 12_500


def test_exclusive_contract_clash(conn: sqlite3.Connection) -> None:
    make_company(conn)
    sign_cast_contract(conn, "ADA", exclusive=True)
    other = people.add_contract(
        conn,
        ACTOR,
        person_code="ADA",
        production_code="CABARET",
        engagement="cast",
        starts_on="2026-10-01",
        ends_on="2026-12-31",
        weekly_fee_cents=50_000,
    )
    people.set_contract_status(conn, ACTOR, int(other["id"]), "offered")
    with pytest.raises(ConflictError):
        people.set_contract_status(conn, ACTOR, int(other["id"]), "signed")
    # A non-overlapping engagement signs fine once dates move past Hamlet.
    later = people.add_contract(
        conn,
        ACTOR,
        person_code="BEN",
        production_code="CABARET",
        engagement="cast",
        starts_on="2027-01-05",
        ends_on="2027-03-01",
        weekly_fee_cents=50_000,
        exclusive=True,
    )
    people.set_contract_status(conn, ACTOR, int(later["id"]), "offered")
    signed = people.set_contract_status(conn, ACTOR, int(later["id"]), "signed")
    assert signed["status"] == "signed"


def test_unavailability_blocks_signing(conn: sqlite3.Connection) -> None:
    make_company(conn)
    people.add_unavailability(
        conn,
        ACTOR,
        person_code="BEN",
        starts_on="2026-10-10",
        ends_on="2026-10-20",
        reason="filming",
    )
    contract = people.add_contract(
        conn,
        ACTOR,
        person_code="BEN",
        production_code="HAMLET",
        engagement="cast",
        starts_on="2026-09-01",
        ends_on="2026-11-30",
        weekly_fee_cents=80_000,
    )
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "offered")
    with pytest.raises(ConflictError):
        people.set_contract_status(conn, ACTOR, int(contract["id"]), "signed")
    conflicts = people.availability_conflicts(conn, "BEN", "2026-10-01", "2026-10-31")
    assert len(conflicts) == 1
    assert people.availability_conflicts(conn, "BEN", "2026-12-01", "2026-12-31") == []
    assert len(people.list_unavailability(conn, "BEN")) == 1


def test_casting_requires_signed_contract(conn: sqlite3.Connection) -> None:
    make_company(conn)
    offer = people.offer_casting(
        conn, ACTOR, production_code="HAMLET", role_code="HAMLET", person_code="ADA"
    )
    with pytest.raises(StateError):
        people.set_casting_status(conn, ACTOR, int(offer["id"]), "confirmed")
    sign_cast_contract(conn, "ADA")
    confirmed = people.set_casting_status(conn, ACTOR, int(offer["id"]), "confirmed")
    assert confirmed["status"] == "confirmed"


def test_casting_principal_rules(conn: sqlite3.Connection) -> None:
    make_company(conn)
    for code in ("ADA", "BEN", "CY"):
        sign_cast_contract(conn, code)
    ada = people.offer_casting(
        conn, ACTOR, production_code="HAMLET", role_code="HAMLET", person_code="ADA"
    )
    people.set_casting_status(conn, ACTOR, int(ada["id"]), "confirmed")
    ben = people.offer_casting(
        conn, ACTOR, production_code="HAMLET", role_code="HAMLET", person_code="BEN"
    )
    with pytest.raises(ConflictError):  # principal already taken
        people.set_casting_status(conn, ACTOR, int(ben["id"]), "confirmed")
    with pytest.raises(ConflictError):  # cannot understudy own role
        people.offer_casting(
            conn,
            ACTOR,
            production_code="HAMLET",
            role_code="HAMLET",
            person_code="ADA",
            kind="understudy",
        )
    ophelia = people.offer_casting(
        conn, ACTOR, production_code="HAMLET", role_code="OPHELIA", person_code="ADA"
    )
    with pytest.raises(ConflictError):  # double principal
        people.set_casting_status(conn, ACTOR, int(ophelia["id"]), "confirmed")
    # Ensemble roles take many principals.
    for code in ("BEN", "CY"):
        offer = people.offer_casting(
            conn, ACTOR, production_code="HAMLET", role_code="COURTIERS", person_code=code
        )
        people.set_casting_status(conn, ACTOR, int(offer["id"]), "confirmed")
    # Understudy cover for Hamlet from Ben (withdraw his principal offer first).
    people.set_casting_status(conn, ACTOR, int(ben["id"]), "withdrawn")
    cover = people.offer_casting(
        conn,
        ACTOR,
        production_code="HAMLET",
        role_code="HAMLET",
        person_code="BEN",
        kind="understudy",
    )
    people.set_casting_status(conn, ACTOR, int(cover["id"]), "confirmed")
    cast = people.cast_list(conn, "HAMLET")
    gaps = {(g["role_code"], g["gap"]) for g in cast["gaps"]}
    assert ("OPHELIA", "no_principal") in gaps
    assert ("HAMLET", "no_understudy") not in gaps


def test_casting_offer_conflicts_and_final_states(conn: sqlite3.Connection) -> None:
    make_company(conn)
    offer = people.offer_casting(
        conn, ACTOR, production_code="HAMLET", role_code="OPHELIA", person_code="ADA"
    )
    with pytest.raises(ConflictError):
        people.offer_casting(
            conn, ACTOR, production_code="HAMLET", role_code="OPHELIA", person_code="ADA"
        )
    people.set_casting_status(conn, ACTOR, int(offer["id"]), "declined")
    with pytest.raises(StateError):
        people.set_casting_status(conn, ACTOR, int(offer["id"]), "confirmed")
    productions.cut_role(conn, ACTOR, "HAMLET", "OPHELIA")
    with pytest.raises(StateError):
        people.offer_casting(
            conn, ACTOR, production_code="HAMLET", role_code="OPHELIA", person_code="BEN"
        )


def test_cli_people_flow(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("role", "add", "HAMLET", "hamlet", "Hamlet", "--understudy-required") == 0
    assert (
        run(
            "person",
            "add",
            "ada",
            "Ada Actor",
            "ada@example.com",
            "--discipline",
            "actor",
            "--union",
        )
        == 0
    )
    assert run("person", "list", "--discipline", "actor") == 0
    assert run("person", "show", "ADA") == 0
    assert (
        run(
            "contract",
            "add",
            "ADA",
            "HAMLET",
            "cast",
            "2026-09-01",
            "2026-11-30",
            "--weekly-fee",
            "900",
            "--per-performance-fee",
            "125",
        )
        == 0
    )
    assert run("contract", "list", "--production", "HAMLET") == 0
    assert run("contract", "status", "1", "offered") == 0
    assert run("contract", "status", "1", "signed") == 0
    assert run("contract", "estimate", "1", "--performances", "20") == 0
    assert "$14200.00" in capsys.readouterr().out
    assert run("casting", "offer", "HAMLET", "HAMLET", "ADA") == 0
    assert run("casting", "status", "1", "confirmed") == 0
    assert run("casting", "list", "HAMLET") == 0
    assert "no_understudy" in capsys.readouterr().out
    assert run("availability", "add", "ADA", "2026-12-24", "2026-12-26", "--reason", "holiday") == 0
    assert run("availability", "list", "ADA") == 0
    assert run("availability", "check", "ADA", "2026-12-01", "2026-12-31") == 1
    assert run("availability", "check", "ADA", "2027-01-01", "2027-01-31") == 0
