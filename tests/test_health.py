"""Company health: practitioners, episodes, appointments, fitness."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import health, people
from cuelight.db import SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    people.add_person(
        conn,
        ACTOR,
        code="ivy",
        name="Ivy Lead",
        email="ivy@example.com",
        disciplines=("actor",),
    )
    people.add_person(
        conn,
        ACTOR,
        code="jay",
        name="Jay Swing",
        email="jay@example.com",
        disciplines=("actor",),
    )
    health.add_practitioner(
        conn,
        ACTOR,
        code="physio1",
        name="Pat Physio",
        kind="physio",
        email="pat@clinic.example",
        session_fee_cents=8_000,
        session_minutes=45,
    )
    health.add_practitioner(
        conn,
        ACTOR,
        code="voice1",
        name="Vera Voice",
        kind="vocal_coach",
        email="vera@voice.example",
        session_fee_cents=6_000,
        session_minutes=30,
    )
    return conn


def episode(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "person_code": "ivy",
        "kind": "injury",
        "description": "Rolled ankle in the fight call",
        "started_on": "2026-09-20",
        "body_area": "left ankle",
        "fitness": "unfit",
        "production_code": "HAMLET",
    }
    values.update(overrides)
    return health.add_episode(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_practitioner_registration(house: sqlite3.Connection) -> None:
    practitioner = health.get_practitioner(house, "physio1")
    assert practitioner["session_fee_cents"] == 8_000
    with pytest.raises(ConflictError):
        health.add_practitioner(
            house,
            ACTOR,
            code="PHYSIO1",
            name="Again",
            kind="physio",
            email="a@b.example",
        )
    with pytest.raises(ValidationError):
        health.add_practitioner(
            house,
            ACTOR,
            code="x1",
            name="X",
            kind="astrologer",
            email="x@b.example",
        )
    listed = health.list_practitioners(house, kind="vocal_coach")
    assert [p["code"] for p in listed] == ["VOICE1"]


def test_episode_lifecycle_and_clearance_gate(house: sqlite3.Connection) -> None:
    case = episode(house)
    assert case["status"] == "open"
    assert case["fitness"] == "unfit"
    with pytest.raises(StateError):  # cannot clear while unfit
        health.clear_episode(
            house, ACTOR, int(case["id"]), cleared_on="2026-09-27", note="All good"
        )
    modified = health.set_fitness(
        house,
        ACTOR,
        int(case["id"]),
        fitness="modified",
        note="Mark the dance",
        expected_return_on="2026-10-05",
    )
    assert modified["status"] == "under_treatment"
    assert modified["expected_return_on"] == "2026-10-05"
    health.set_fitness(house, ACTOR, int(case["id"]), fitness="fit")
    cleared = health.clear_episode(
        house,
        ACTOR,
        int(case["id"]),
        cleared_on="2026-10-04",
        note="Full range, cleared for lifts",
    )
    assert cleared["status"] == "cleared"
    with pytest.raises(StateError):  # fitness settled after clearance
        health.set_fitness(house, ACTOR, int(case["id"]), fitness="modified")
    closed = health.close_episode(house, ACTOR, int(case["id"]))
    assert closed["status"] == "closed"


def test_episode_validation(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # return before start
        episode(house, expected_return_on="2026-09-01")
    with pytest.raises(NotFoundError):  # unknown production
        episode(house, production_code="MACBETH")
    with pytest.raises(NotFoundError):  # unknown person
        episode(house, person_code="nobody")
    with pytest.raises(ValidationError):  # unknown kind
        episode(house, kind="cursed")


def test_appointment_clashes_both_ways(house: sqlite3.Connection) -> None:
    case = episode(house)
    first = health.book_appointment(
        house,
        ACTOR,
        practitioner_code="PHYSIO1",
        person_code="ivy",
        starts_at="2026-09-21T10:00",
        episode_id=int(case["id"]),
    )
    assert first["minutes"] == 45
    assert first["fee_cents"] == 8_000
    assert health.get_episode(house, int(case["id"]))["status"] == "under_treatment"
    with pytest.raises(ConflictError):  # practitioner busy
        health.book_appointment(
            house,
            ACTOR,
            practitioner_code="PHYSIO1",
            person_code="jay",
            starts_at="2026-09-21T10:30",
        )
    with pytest.raises(ConflictError):  # person busy elsewhere
        health.book_appointment(
            house,
            ACTOR,
            practitioner_code="VOICE1",
            person_code="ivy",
            starts_at="2026-09-21T10:15",
        )
    back_to_back = health.book_appointment(
        house,
        ACTOR,
        practitioner_code="PHYSIO1",
        person_code="jay",
        starts_at="2026-09-21T10:45",
    )
    assert back_to_back["status"] == "booked"
    with pytest.raises(ValidationError):  # episode belongs to someone else
        health.book_appointment(
            house,
            ACTOR,
            practitioner_code="VOICE1",
            person_code="jay",
            starts_at="2026-09-22T10:00",
            episode_id=int(case["id"]),
        )


def test_appointment_charges_and_late_cancel(house: sqlite3.Connection) -> None:
    attended = health.book_appointment(
        house,
        ACTOR,
        practitioner_code="PHYSIO1",
        person_code="ivy",
        starts_at="2026-09-21T10:00",
    )
    settled = health.attend_appointment(house, ACTOR, int(attended["id"]))
    assert settled["charge_cents"] == 8_000
    with pytest.raises(StateError):  # already settled
        health.attend_appointment(house, ACTOR, int(attended["id"]))

    early = health.book_appointment(
        house,
        ACTOR,
        practitioner_code="PHYSIO1",
        person_code="ivy",
        starts_at="2026-09-25T10:00",
    )
    cancelled = health.cancel_appointment(
        house, ACTOR, int(early["id"]), cancelled_at="2026-09-23T10:00"
    )
    assert cancelled["charge_cents"] == 0  # more than 24h ahead

    late = health.book_appointment(
        house,
        ACTOR,
        practitioner_code="PHYSIO1",
        person_code="ivy",
        starts_at="2026-09-26T10:00",
        fee_cents=7_501,
    )
    charged = health.cancel_appointment(
        house, ACTOR, int(late["id"]), cancelled_at="2026-09-26T08:00"
    )
    assert charged["charge_cents"] == 3_751  # half, rounded up

    ghost = health.book_appointment(
        house,
        ACTOR,
        practitioner_code="VOICE1",
        person_code="jay",
        starts_at="2026-09-26T12:00",
    )
    no_show = health.no_show_appointment(house, ACTOR, int(ghost["id"]))
    assert no_show["charge_cents"] == 6_000


def test_invoice_and_payment_bounds(house: sqlite3.Connection) -> None:
    booked = health.book_appointment(
        house,
        ACTOR,
        practitioner_code="PHYSIO1",
        person_code="ivy",
        starts_at="2026-09-21T10:00",
    )
    with pytest.raises(StateError):  # nothing to invoice yet
        health.invoice_appointment(
            house,
            ACTOR,
            int(booked["id"]),
            invoiced_on="2026-09-22",
            reference="INV-1",
        )
    health.attend_appointment(house, ACTOR, int(booked["id"]))
    with pytest.raises(StateError):  # pay before invoice
        health.pay_appointment(
            house,
            ACTOR,
            int(booked["id"]),
            amount_cents=8_000,
            paid_on="2026-09-23",
        )
    invoiced = health.invoice_appointment(
        house, ACTOR, int(booked["id"]), invoiced_on="2026-09-22", reference="INV-1"
    )
    assert invoiced["owed_cents"] == 8_000
    with pytest.raises(StateError):  # invoice once only
        health.invoice_appointment(
            house,
            ACTOR,
            int(booked["id"]),
            invoiced_on="2026-09-23",
            reference="INV-2",
        )
    with pytest.raises(ValidationError):  # overpayment
        health.pay_appointment(
            house,
            ACTOR,
            int(booked["id"]),
            amount_cents=8_001,
            paid_on="2026-09-23",
        )
    part = health.pay_appointment(
        house, ACTOR, int(booked["id"]), amount_cents=3_000, paid_on="2026-09-23"
    )
    assert part["owed_cents"] == 5_000
    done = health.pay_appointment(
        house,
        ACTOR,
        int(booked["id"]),
        amount_cents=5_000,
        paid_on="2026-09-24",
        reference="BANK-9",
    )
    assert done["owed_cents"] == 0


def test_inactive_practitioner_rules(house: sqlite3.Connection) -> None:
    health.book_appointment(
        house,
        ACTOR,
        practitioner_code="VOICE1",
        person_code="jay",
        starts_at="2026-09-21T10:00",
    )
    with pytest.raises(StateError):  # booked sessions block deactivation
        health.set_practitioner_status(house, ACTOR, "VOICE1", "inactive")
    health.set_practitioner_status(house, ACTOR, "PHYSIO1", "inactive")
    with pytest.raises(StateError):  # inactive takes no bookings
        health.book_appointment(
            house,
            ACTOR,
            practitioner_code="PHYSIO1",
            person_code="ivy",
            starts_at="2026-09-21T10:00",
        )


def test_fitness_and_long_episode_reports(house: sqlite3.Connection) -> None:
    ankle = episode(house)
    voice = episode(
        house,
        person_code="jay",
        kind="vocal",
        fitness="modified",
        description="Vocal fatigue",
        body_area="voice",
        started_on="2026-08-01",
    )
    report = health.fitness_report(house, on="2026-09-25")
    assert [e["id"] for e in report["unfit"]] == [ankle["id"]]
    assert [e["id"] for e in report["modified"]] == [voice["id"]]
    before = health.fitness_report(house, on="2026-07-01")
    assert before["unfit"] == [] and before["modified"] == []
    long_ones = health.long_episodes_report(house, on="2026-09-25", min_days=28)
    assert [e["id"] for e in long_ones] == [voice["id"]]
    assert long_ones[0]["age_days"] == 55


def test_cost_and_outstanding_reports(house: sqlite3.Connection) -> None:
    case = episode(house)
    first = health.book_appointment(
        house,
        ACTOR,
        practitioner_code="PHYSIO1",
        person_code="ivy",
        starts_at="2026-09-21T10:00",
        episode_id=int(case["id"]),
    )
    second = health.book_appointment(
        house,
        ACTOR,
        practitioner_code="PHYSIO1",
        person_code="ivy",
        starts_at="2026-09-23T10:00",
        episode_id=int(case["id"]),
    )
    health.attend_appointment(house, ACTOR, int(first["id"]))
    health.no_show_appointment(house, ACTOR, int(second["id"]))
    health.invoice_appointment(
        house, ACTOR, int(first["id"]), invoiced_on="2026-09-24", reference="INV-1"
    )
    health.pay_appointment(house, ACTOR, int(first["id"]), amount_cents=8_000, paid_on="2026-09-25")
    cost = health.production_cost_report(house, "HAMLET")
    assert cost["episodes"] == 1
    assert cost["appointments"] == 2
    assert cost["charged_cents"] == 16_000
    assert cost["attended_cents"] == 8_000
    outstanding = health.outstanding_report(house)
    assert outstanding["uninvoiced_cents"] == 8_000
    assert outstanding["invoiced_cents"] == 8_000
    assert outstanding["paid_cents"] == 8_000
    assert outstanding["outstanding_cents"] == 0
    practitioners = health.practitioner_report(house)
    physio = next(p for p in practitioners if p["practitioner_code"] == "PHYSIO1")
    assert physio["attended"] == 1
    assert physio["no_shows"] == 1
    assert physio["no_show_pct"] == 50.0
    assert physio["charged_cents"] == 16_000


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("init") == 0
    assert run("person", "add", "ivy", "Ivy Lead", "ivy@example.com") == 0
    assert (
        run(
            "health",
            "practitioner-add",
            "physio1",
            "Pat Physio",
            "physio",
            "pat@clinic.example",
            "--fee",
            "80.00",
            "--minutes",
            "45",
        )
        == 0
    )
    assert (
        run(
            "health",
            "episode-add",
            "ivy",
            "injury",
            "Rolled ankle",
            "2026-09-20",
            "--fitness",
            "unfit",
            "--body-area",
            "left ankle",
        )
        == 0
    )
    assert "unfit" in capsys.readouterr().out
    assert (
        run(
            "health",
            "appointment-book",
            "PHYSIO1",
            "ivy",
            "2026-09-21T10:00",
            "--episode",
            "1",
        )
        == 0
    )
    assert run("health", "appointment-attend", "1") == 0
    assert run("health", "appointment-invoice", "1", "2026-09-22", "INV-1") == 0
    assert run("health", "appointment-pay", "1", "80.00", "2026-09-23") == 0
    assert run("health", "fitness", "2026-09-25") == 0
    assert "Unfit: 1" in capsys.readouterr().out
    assert run("health", "episode-fitness", "1", "fit") == 0
    assert run("health", "episode-clear", "1", "2026-10-04", "--note", "Cleared for lifts") == 0
    assert run("health", "episode-close", "1") == 0
    assert run("health", "practitioner-list") == 0
    assert run("health", "episode-list") == 0
    assert run("health", "appointment-list") == 0
    assert run("health", "practitioners") == 0
    assert run("health", "outstanding") == 0
    assert run("health", "long-episodes", "2026-10-25") == 0


def test_schema_version(house: sqlite3.Connection) -> None:
    assert current_version(house) == SCHEMA_VERSION >= 41
