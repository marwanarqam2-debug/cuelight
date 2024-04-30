"""Animals: welfare gates, rest rules, sign-off, incidents, transport."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import animals, boxoffice, people, productions, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

OTHER = "Priya Front"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_venue(conn, ACTOR, code="annex", name="Annex Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main House")
    venues.add_stage(conn, ACTOR, venue_code="ANNEX", code="studio", name="Studio")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    productions.add_production(conn, ACTOR, code="macbeth", title="Macbeth", runtime_minutes=120)
    productions.set_production_status(conn, ACTOR, "MACBETH", "approved")
    people.add_person(
        conn,
        ACTOR,
        code="ana",
        name="Ana Handler",
        email="ana@example.com",
        disciplines=("other",),
    )
    animals.register_handler(
        conn,
        ACTOR,
        code="h1",
        full_name="Hana One",
        licence_number="LIC-H1",
        issued_on="2026-01-01",
        expires_on="2028-01-01",
        person_code="ANA",
    )
    animals.create_housing(
        conn,
        ACTOR,
        code="ken1",
        name="Stage-door kennels",
        venue_code="GRAND",
        capacity=2,
        max_weight_grams=40_000,
        categories=("dog", "cat"),
    )
    animals.inspect_housing(
        conn,
        ACTOR,
        "KEN1",
        inspected_on="2026-01-10",
        inspector="Licensing",
        outcome="pass",
    )
    animals.register_animal(
        conn,
        ACTOR,
        code="rex",
        name="Rex",
        species="Dog",
        category="dog",
        breed="Border collie",
        sex="male",
        born_on="2022-01-01",
        weight_grams=20_000,
        microchip="CHIP-1",
        licence_number="AN-1",
        owner_name="Omar Owner",
        agency_name="Stage Paws",
        handler_code="H1",
    )
    animals.record_vet_check(
        conn,
        ACTOR,
        "REX",
        checked_on="2026-01-05",
        vet_name="Dr Vet",
        expires_on="2027-01-05",
        cost_cents=8_000,
    )
    animals.place_animal(conn, ACTOR, "REX", "KEN1", from_on="2026-08-01")
    animals.create_engagement(
        conn,
        ACTOR,
        code="eng1",
        animal_code="REX",
        production_code="HAMLET",
        handler_code="H1",
        starts_on="2026-09-01",
        ends_on="2026-09-30",
        fee_cents=15_000,
        rehearsal_fee_cents=5_000,
        cancel_fee_bp=5_000,
    )
    animals.activate_engagement(conn, ACTOR, "ENG1", on="2026-08-15")
    return conn


def performance(
    conn: sqlite3.Connection,
    starts_at: str,
    production: str = "HAMLET",
    venue: str = "GRAND",
    stage: str = "MAIN",
) -> dict:
    return boxoffice.add_performance(
        conn,
        ACTOR,
        production_code=production,
        venue_code=venue,
        stage_code=stage,
        starts_at=starts_at,
    )


def schedule(conn: sqlite3.Connection, starts_at: str, **overrides: object) -> dict:
    perf = performance(conn, starts_at)
    values: dict[str, object] = {}
    values.update(overrides)
    return animals.schedule_appearance(
        conn,
        ACTOR,
        "ENG1",
        int(perf["id"]),
        **values,  # type: ignore[arg-type]
    )


def test_handler_licence_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):
        animals.register_handler(
            house,
            ACTOR,
            code="h2",
            full_name="Hana Two",
            licence_number="LIC-H1",
            issued_on="2026-01-01",
            expires_on="2028-01-01",
        )
    with pytest.raises(ValidationError):  # expiry must follow issue
        animals.register_handler(
            house,
            ACTOR,
            code="h2",
            full_name="Hana Two",
            licence_number="LIC-H2",
            issued_on="2026-01-01",
            expires_on="2026-01-01",
        )
    animals.register_handler(
        house,
        ACTOR,
        code="cat1",
        full_name="Cat Person",
        licence_number="LIC-C1",
        issued_on="2026-01-01",
        expires_on="2028-01-01",
        licence_kind="other",
        scope="cat",
    )
    # A cat-scoped handler cannot take a dog engagement or appearance.
    with pytest.raises(StateError) as excinfo:
        animals.create_engagement(
            house,
            ACTOR,
            code="eng2",
            animal_code="REX",
            production_code="MACBETH",
            handler_code="CAT1",
            starts_on="2026-10-01",
            ends_on="2026-10-31",
        )
    assert "scope" in str(excinfo.value)
    perf = performance(house, "2026-09-10T19:30")
    verdict = animals.check_appearance(house, "ENG1", int(perf["id"]), handler_code="CAT1")
    assert not verdict["ok"] and any("scope" in r for r in verdict["reasons"])
    # Expired licence on the day blocks too.
    animals.register_handler(
        house,
        ACTOR,
        code="h9",
        full_name="Short Licence",
        licence_number="LIC-H9",
        issued_on="2025-01-01",
        expires_on="2026-09-05",
    )
    late = performance(house, "2026-09-20T19:30")
    verdict = animals.check_appearance(house, "ENG1", int(late["id"]), handler_code="H9")
    assert not verdict["ok"] and any("not current" in r for r in verdict["reasons"])
    animals.renew_handler(house, ACTOR, "H9", issued_on="2026-09-06", expires_on="2028-09-06")
    assert animals.check_appearance(house, "ENG1", int(late["id"]), handler_code="H9")["ok"]
    with pytest.raises(ValidationError):  # renewal cannot predate the licence
        animals.renew_handler(house, ACTOR, "H9", issued_on="2026-09-01", expires_on="2028-09-01")
    with pytest.raises(ValidationError):  # suspension needs a note
        animals.set_handler_status(house, ACTOR, "H9", "suspended", on="2026-09-07")
    animals.set_handler_status(
        house, ACTOR, "H9", "suspended", on="2026-09-07", note="Under review"
    )
    verdict = animals.check_appearance(house, "ENG1", int(late["id"]), handler_code="H9")
    assert not verdict["ok"] and any("suspended" in r for r in verdict["reasons"])
    animals.set_handler_status(house, ACTOR, "H9", "active", on="2026-09-08")
    animals.set_handler_status(
        house, ACTOR, "H9", "revoked", on="2026-09-09", note="Licence withdrawn"
    )
    with pytest.raises(StateError):  # revoked is terminal
        animals.set_handler_status(house, ACTOR, "H9", "active", on="2026-09-10")
    with pytest.raises(StateError):
        animals.renew_handler(house, ACTOR, "H9", issued_on="2026-09-10", expires_on="2028-09-10")
    assert len(animals.list_handlers(house, status="active")) == 2
    assert animals.get_handler(house, "H1")["animals"] == 1
    with pytest.raises(NotFoundError):
        animals.get_handler(house, "NOPE")


def test_housing_capacity_category_weight_quarantine(house: sqlite3.Connection) -> None:
    housing = animals.get_housing(house, "KEN1")
    assert housing["occupants"] == 1 and housing["places_left"] == 1
    assert housing["inspection_due_on"] == "2026-07-11"
    with pytest.raises(ValidationError):  # failed inspection needs findings
        animals.inspect_housing(
            house,
            ACTOR,
            "KEN1",
            inspected_on="2026-03-01",
            inspector="Licensing",
            outcome="fail",
        )
    with pytest.raises(ValidationError):  # inspections cannot be backdated
        animals.inspect_housing(
            house,
            ACTOR,
            "KEN1",
            inspected_on="2026-01-01",
            inspector="Licensing",
            outcome="pass",
        )
    animals.register_animal(
        house,
        ACTOR,
        code="fido",
        name="Fido",
        species="Dog",
        category="dog",
        born_on="2023-01-01",
        weight_grams=10_000,
        microchip="CHIP-2",
    )
    animals.register_animal(
        house,
        ACTOR,
        code="bruno",
        name="Bruno",
        species="Dog",
        category="dog",
        born_on="2023-01-01",
        weight_grams=45_000,
        microchip="CHIP-3",
    )
    animals.register_animal(
        house,
        ACTOR,
        code="dove",
        name="Dove",
        species="Dove",
        category="bird",
        born_on="2024-01-01",
        weight_grams=300,
        microchip="CHIP-4",
    )
    with pytest.raises(StateError) as excinfo:  # over the weight limit
        animals.place_animal(house, ACTOR, "BRUNO", "KEN1", from_on="2026-08-02")
    assert "limit" in str(excinfo.value)
    with pytest.raises(StateError) as excinfo:  # birds not taken here
        animals.place_animal(house, ACTOR, "DOVE", "KEN1", from_on="2026-08-02")
    assert "bird" in str(excinfo.value)
    animals.place_animal(house, ACTOR, "FIDO", "KEN1", from_on="2026-08-02")
    assert animals.get_housing(house, "KEN1")["places_left"] == 0
    animals.register_animal(
        house,
        ACTOR,
        code="pip",
        name="Pip",
        species="Cat",
        category="cat",
        born_on="2023-06-01",
        weight_grams=4_000,
        microchip="CHIP-5",
    )
    with pytest.raises(StateError) as excinfo:  # full
        animals.place_animal(house, ACTOR, "PIP", "KEN1", from_on="2026-08-03")
    assert "full" in str(excinfo.value)
    with pytest.raises(StateError):  # already housed
        animals.place_animal(house, ACTOR, "REX", "KEN1", from_on="2026-08-03")
    with pytest.raises(StateError):  # cannot close occupied housing
        animals.close_housing(house, ACTOR, "KEN1", on="2026-08-04", note="Done")
    # A failed inspection quarantines: no new placements, and an animal
    # already inside cannot appear until it passes again.
    animals.end_placement(house, ACTOR, "FIDO", to_on="2026-08-05")
    animals.inspect_housing(
        house,
        ACTOR,
        "KEN1",
        inspected_on="2026-08-06",
        inspector="Licensing",
        outcome="fail",
        findings="Drainage blocked",
    )
    assert animals.get_housing(house, "KEN1")["status"] == "quarantined"
    with pytest.raises(StateError):
        animals.place_animal(house, ACTOR, "PIP", "KEN1", from_on="2026-08-07")
    perf = performance(house, "2026-09-10T19:30")
    verdict = animals.check_appearance(house, "ENG1", int(perf["id"]))
    assert not verdict["ok"] and any("quarantined" in r for r in verdict["reasons"])
    animals.inspect_housing(
        house,
        ACTOR,
        "KEN1",
        inspected_on="2026-08-08",
        inspector="Licensing",
        outcome="pass",
        findings="Drainage fixed",
    )
    assert animals.check_appearance(house, "ENG1", int(perf["id"]))["ok"]
    assert len(animals.list_housing_inspections(house, "KEN1")) == 3
    animals.create_housing(
        house, ACTOR, code="ken2", name="Spare kennels", venue_code="GRAND", capacity=1
    )
    assert (
        animals.close_housing(house, ACTOR, "KEN2", on="2026-08-09", note="Surplus")["status"]
        == "closed"
    )
    with pytest.raises(StateError):
        animals.place_animal(house, ACTOR, "PIP", "KEN2", from_on="2026-08-10")
    assert len(animals.list_housing(house, venue_code="GRAND", status="active")) == 1
    assert len(animals.list_placements(house, housing_code="KEN1", open_only=True)) == 1


def test_animal_register_and_weight(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):  # microchip is unique
        animals.register_animal(
            house,
            ACTOR,
            code="rex2",
            name="Rex Two",
            species="Dog",
            category="dog",
            microchip="CHIP-1",
        )
    with pytest.raises(ConflictError):
        animals.register_animal(
            house, ACTOR, code="rex", name="Rex Two", species="Dog", category="dog"
        )
    with pytest.raises(ValidationError):  # age window must be sane
        animals.register_animal(
            house,
            ACTOR,
            code="old",
            name="Old",
            species="Dog",
            category="dog",
            min_age_months=200,
            max_age_years=10,
        )
    animal = animals.get_animal(house, "REX")
    assert animal["housing_code"] == "KEN1" and animal["venue_code"] == "GRAND"
    assert animal["last_vet_outcome"] == "fit"
    assert animal["vet_expires_on"] == "2027-01-05"
    with pytest.raises(StateError):  # would bust the kennel weight limit
        animals.update_weight(house, ACTOR, "REX", weight_grams=41_000, on="2026-08-10")
    assert (
        animals.update_weight(house, ACTOR, "REX", weight_grams=21_000, on="2026-08-10")[
            "weight_grams"
        ]
        == 21_000
    )
    assert len(animals.list_animals(house, category="dog", housing_code="KEN1")) == 1
    with pytest.raises(NotFoundError):
        animals.get_animal(house, "NOPE")


def test_vet_check_expiry_unfit_and_conditions(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # conditions must be spelled out
        animals.record_vet_check(
            house,
            ACTOR,
            "REX",
            checked_on="2026-02-01",
            vet_name="Dr Vet",
            outcome="fit_with_conditions",
        )
    with pytest.raises(ValidationError):  # cannot predate the latest check
        animals.record_vet_check(house, ACTOR, "REX", checked_on="2026-01-01", vet_name="Dr Vet")
    # An animal with no vet check at all cannot appear.
    animals.register_animal(
        house,
        ACTOR,
        code="fido",
        name="Fido",
        species="Dog",
        category="dog",
        born_on="2023-01-01",
        weight_grams=10_000,
        microchip="CHIP-2",
    )
    animals.place_animal(house, ACTOR, "FIDO", "KEN1", from_on="2026-08-01")
    animals.create_engagement(
        house,
        ACTOR,
        code="engf",
        animal_code="FIDO",
        production_code="HAMLET",
        handler_code="H1",
        starts_on="2026-09-01",
        ends_on="2026-09-30",
        fee_cents=10_000,
    )
    with pytest.raises(StateError) as excinfo:  # activation needs a vet check
        animals.activate_engagement(house, ACTOR, "ENGF", on="2026-08-15")
    assert "veterinary" in str(excinfo.value)
    # Unfit suspends; a later fit check reinstates.
    animals.record_vet_check(
        house,
        ACTOR,
        "REX",
        checked_on="2026-08-20",
        vet_name="Dr Vet",
        outcome="unfit",
        notes="Limping",
    )
    assert animals.get_animal(house, "REX")["status"] == "suspended"
    perf = performance(house, "2026-09-10T19:30")
    verdict = animals.check_appearance(house, "ENG1", int(perf["id"]))
    assert not verdict["ok"]
    assert any("unfit" in r or "suspended" in r for r in verdict["reasons"])
    animals.record_vet_check(
        house,
        ACTOR,
        "REX",
        checked_on="2026-08-27",
        vet_name="Dr Vet",
        outcome="fit_with_conditions",
        conditions="No stairs; short scenes only",
        expires_on="2026-12-31",
    )
    assert animals.get_animal(house, "REX")["status"] == "active"
    assert animals.check_appearance(house, "ENG1", int(perf["id"]))["ok"]
    # Sign-off must acknowledge the conditions.
    appearance = animals.schedule_appearance(house, ACTOR, "ENG1", int(perf["id"]))
    with pytest.raises(ValidationError):
        animals.sign_off_appearance(
            house,
            ACTOR,
            int(appearance["id"]),
            handler_code="H1",
            at="2026-09-10T18:00",
        )
    signoff = animals.sign_off_appearance(
        house,
        ACTOR,
        int(appearance["id"]),
        handler_code="H1",
        at="2026-09-10T18:00",
        conditions_acknowledged=True,
    )
    assert signoff["outcome"] == "pass"
    # Expiry: a check that lapses before the performance blocks it.
    animals.record_vet_check(
        house,
        ACTOR,
        "REX",
        checked_on="2026-09-11",
        vet_name="Dr Vet",
        expires_on="2026-09-15",
    )
    late = performance(house, "2026-09-20T19:30")
    verdict = animals.check_appearance(house, "ENG1", int(late["id"]))
    assert not verdict["ok"] and any("expired" in r for r in verdict["reasons"])
    assert len(animals.list_vet_checks(house, "REX")) == 4


def test_appearance_happy_path_signoff_and_perform(house: sqlite3.Connection) -> None:
    appearance = schedule(house, "2026-09-10T19:30", scene_note="Act 2 entrance")
    assert appearance["status"] == "scheduled"
    assert appearance["fee_cents"] == 15_000
    assert appearance["ends_at"] == "2026-09-10T21:30"
    with pytest.raises(StateError):  # no sign-off, no stage
        animals.perform_appearance(house, ACTOR, int(appearance["id"]), at="2026-09-10T20:00")
    with pytest.raises(ValidationError):  # too early to sign off
        animals.sign_off_appearance(
            house,
            ACTOR,
            int(appearance["id"]),
            handler_code="H1",
            at="2026-09-10T06:00",
        )
    with pytest.raises(ValidationError):  # after curtain
        animals.sign_off_appearance(
            house,
            ACTOR,
            int(appearance["id"]),
            handler_code="H1",
            at="2026-09-10T19:45",
        )
    # A failed checklist is recorded and the animal stays off stage.
    failed = animals.sign_off_appearance(
        house,
        ACTOR,
        int(appearance["id"]),
        handler_code="H1",
        at="2026-09-10T18:00",
        rested=False,
        note="Kennels noisy all afternoon",
    )
    assert failed["outcome"] == "fail"
    assert animals.get_appearance(house, int(appearance["id"]))["status"] == "scheduled"
    passed = animals.sign_off_appearance(
        house, ACTOR, int(appearance["id"]), handler_code="H1", at="2026-09-10T18:30"
    )
    assert passed["outcome"] == "pass"
    assert len(animals.list_signoffs(house, int(appearance["id"]))) == 2
    with pytest.raises(ValidationError):  # cannot perform before curtain
        animals.perform_appearance(house, ACTOR, int(appearance["id"]), at="2026-09-10T19:00")
    done = animals.perform_appearance(house, ACTOR, int(appearance["id"]), at="2026-09-10T20:15")
    assert done["status"] == "performed" and done["fee_due_cents"] == 15_000
    engagement = animals.get_engagement(house, "ENG1")
    assert engagement["appearances_performed"] == 1
    assert engagement["fees_due_cents"] == 15_000
    assert animals.get_animal(house, "REX")["appearances_performed"] == 1


def test_appearance_booking_gates(house: sqlite3.Connection) -> None:
    # Wrong production for the engagement.
    other = performance(
        house, "2026-09-10T19:30", production="MACBETH", venue="ANNEX", stage="STUDIO"
    )
    verdict = animals.check_appearance(house, "ENG1", int(other["id"]))
    assert not verdict["ok"] and any("MACBETH" in r for r in verdict["reasons"])
    # Outside the engagement dates.
    outside = performance(house, "2026-10-05T19:30")
    verdict = animals.check_appearance(house, "ENG1", int(outside["id"]))
    assert not verdict["ok"] and any("outside the engagement" in r for r in verdict["reasons"])
    # Cancelled performance.
    cancelled = performance(house, "2026-09-12T19:30")
    boxoffice.set_performance_status(house, ACTOR, int(cancelled["id"]), "cancelled")
    verdict = animals.check_appearance(house, "ENG1", int(cancelled["id"]))
    assert not verdict["ok"] and any("cancelled" in r for r in verdict["reasons"])
    # Draft engagement cannot schedule.
    animals.create_engagement(
        house,
        ACTOR,
        code="engd",
        animal_code="REX",
        production_code="HAMLET",
        handler_code="H1",
        starts_on="2026-09-01",
        ends_on="2026-09-30",
    )
    perf = performance(house, "2026-09-14T19:30")
    verdict = animals.check_appearance(house, "ENGD", int(perf["id"]))
    assert not verdict["ok"] and any("draft" in r for r in verdict["reasons"])
    with pytest.raises(StateError):
        animals.schedule_appearance(house, ACTOR, "ENGD", int(perf["id"]))
    # Duplicate appearance in the same performance.
    appearance = animals.schedule_appearance(house, ACTOR, "ENG1", int(perf["id"]))
    verdict = animals.check_appearance(house, "ENG1", int(perf["id"]))
    assert not verdict["ok"] and any("already appears" in r for r in verdict["reasons"])
    # Not housed at the venue (placement ended).
    animals.decide_appearance(
        house,
        ACTOR,
        int(appearance["id"]),
        "cancelled",
        at="2026-08-20T10:00",
        note="Scene cut",
    )
    animals.end_placement(house, ACTOR, "REX", to_on="2026-09-13")
    verdict = animals.check_appearance(house, "ENG1", int(perf["id"]))
    assert not verdict["ok"] and any("not housed" in r for r in verdict["reasons"])


def test_daily_cap_consecutive_days_and_rest(house: sqlite3.Connection) -> None:
    # Two a day is the cap: matinee and evening pass, a third refuses.
    schedule(house, "2026-09-10T14:30")
    schedule(house, "2026-09-10T19:30")
    third = performance(house, "2026-09-10T10:00")
    verdict = animals.check_appearance(house, "ENG1", int(third["id"]))
    assert not verdict["ok"] and any("limit 2 a day" in r for r in verdict["reasons"])
    # Four consecutive days (Sep 14-17) pass; Sep 18 would be a fifth.
    for day in (14, 15, 16, 17):
        schedule(house, f"2026-09-{day}T19:30")
    fifth = performance(house, "2026-09-18T19:30")
    verdict = animals.check_appearance(house, "ENG1", int(fifth["id"]))
    assert not verdict["ok"] and any("consecutive" in r for r in verdict["reasons"])
    # One rest day (Sep 18) makes Sep 19 fine again.
    schedule(house, "2026-09-19T19:30")


def test_mandatory_rest_days_after_full_run(house: sqlite3.Connection) -> None:
    animals.register_animal(
        house,
        ACTOR,
        code="fido",
        name="Fido",
        species="Dog",
        category="dog",
        born_on="2023-01-01",
        weight_grams=10_000,
        microchip="CHIP-2",
        max_consecutive_days=2,
        min_rest_days=2,
        max_appearances_per_day=1,
    )
    animals.record_vet_check(
        house,
        ACTOR,
        "FIDO",
        checked_on="2026-01-05",
        vet_name="Dr Vet",
        expires_on="2027-01-05",
    )
    animals.place_animal(house, ACTOR, "FIDO", "KEN1", from_on="2026-08-01")
    animals.create_engagement(
        house,
        ACTOR,
        code="engf",
        animal_code="FIDO",
        production_code="HAMLET",
        handler_code="H1",
        starts_on="2026-09-01",
        ends_on="2026-09-30",
        fee_cents=10_000,
    )
    animals.activate_engagement(house, ACTOR, "ENGF", on="2026-08-15")

    def book(day: int) -> dict:
        perf = performance(house, f"2026-09-{day:02d}T19:30")
        return animals.check_appearance(house, "ENGF", int(perf["id"])), perf

    for day in (1, 2):
        verdict, perf = book(day)
        assert verdict["ok"]
        animals.schedule_appearance(house, ACTOR, "ENGF", int(perf["id"]))
    # Sep 3 is a third consecutive day; Sep 4 has only one rest day
    # after a full two-day run and the animal needs two.
    verdict, _ = book(3)
    assert not verdict["ok"] and any("consecutive" in r for r in verdict["reasons"])
    verdict, _ = book(4)
    assert not verdict["ok"] and any("rest day" in r for r in verdict["reasons"])
    verdict, perf = book(5)
    assert verdict["ok"]
    animals.schedule_appearance(house, ACTOR, "ENGF", int(perf["id"]))


def test_overlap_animal_and_handler(house: sqlite3.Connection) -> None:
    schedule(house, "2026-09-10T19:30")
    # Same animal, overlapping performance at the other venue.
    animals.create_engagement(
        house,
        ACTOR,
        code="engm",
        animal_code="REX",
        production_code="MACBETH",
        handler_code="H1",
        starts_on="2026-09-01",
        ends_on="2026-09-30",
        fee_cents=12_000,
    )
    animals.activate_engagement(house, ACTOR, "ENGM", on="2026-08-15")
    clash = performance(
        house, "2026-09-10T20:00", production="MACBETH", venue="ANNEX", stage="STUDIO"
    )
    verdict = animals.check_appearance(house, "ENGM", int(clash["id"]))
    assert not verdict["ok"]
    assert any("overlaps appearance" in r for r in verdict["reasons"])
    assert any("housed at GRAND" in r for r in verdict["reasons"])
    # Same handler, different animal, overlapping performance.
    animals.register_animal(
        house,
        ACTOR,
        code="fido",
        name="Fido",
        species="Dog",
        category="dog",
        born_on="2023-01-01",
        weight_grams=10_000,
        microchip="CHIP-2",
    )
    animals.record_vet_check(
        house,
        ACTOR,
        "FIDO",
        checked_on="2026-01-05",
        vet_name="Dr Vet",
        expires_on="2027-01-05",
    )
    animals.create_housing(
        house, ACTOR, code="kena", name="Annex kennels", venue_code="ANNEX", capacity=2
    )
    animals.place_animal(house, ACTOR, "FIDO", "KENA", from_on="2026-08-01")
    animals.create_engagement(
        house,
        ACTOR,
        code="engf",
        animal_code="FIDO",
        production_code="MACBETH",
        handler_code="H1",
        starts_on="2026-09-01",
        ends_on="2026-09-30",
        fee_cents=10_000,
    )
    animals.activate_engagement(house, ACTOR, "ENGF", on="2026-08-15")
    verdict = animals.check_appearance(house, "ENGF", int(clash["id"]))
    assert not verdict["ok"]
    assert any("handler H1 is already" in r for r in verdict["reasons"])
    # But the same handler may present two animals in one performance.
    animals.register_animal(
        house,
        ACTOR,
        code="pip",
        name="Pip",
        species="Cat",
        category="cat",
        born_on="2023-06-01",
        weight_grams=4_000,
        microchip="CHIP-5",
    )
    animals.record_vet_check(
        house,
        ACTOR,
        "PIP",
        checked_on="2026-01-05",
        vet_name="Dr Vet",
        expires_on="2027-01-05",
    )
    animals.place_animal(house, ACTOR, "PIP", "KEN1", from_on="2026-08-01")
    animals.create_engagement(
        house,
        ACTOR,
        code="engp",
        animal_code="PIP",
        production_code="HAMLET",
        handler_code="H1",
        starts_on="2026-09-01",
        ends_on="2026-09-30",
        fee_cents=8_000,
    )
    animals.activate_engagement(house, ACTOR, "ENGP", on="2026-08-15")
    same = animals.list_appearances(house, animal_code="REX")[0]
    verdict = animals.check_appearance(house, "ENGP", int(same["performance_id"]))
    assert verdict["ok"]


def test_age_limits(house: sqlite3.Connection) -> None:
    animals.register_animal(
        house,
        ACTOR,
        code="pup",
        name="Pup",
        species="Dog",
        category="dog",
        born_on="2026-06-01",
        weight_grams=3_000,
        microchip="CHIP-6",
        min_age_months=6,
    )
    animals.record_vet_check(
        house,
        ACTOR,
        "PUP",
        checked_on="2026-08-01",
        vet_name="Dr Vet",
        expires_on="2027-08-01",
    )
    animals.place_animal(house, ACTOR, "PUP", "KEN1", from_on="2026-08-01")
    animals.create_engagement(
        house,
        ACTOR,
        code="engp",
        animal_code="PUP",
        production_code="HAMLET",
        handler_code="H1",
        starts_on="2026-09-01",
        ends_on="2026-12-31",
        fee_cents=6_000,
    )
    animals.activate_engagement(house, ACTOR, "ENGP", on="2026-08-15")
    young = performance(house, "2026-09-10T19:30")
    verdict = animals.check_appearance(house, "ENGP", int(young["id"]))
    assert not verdict["ok"] and any("months old" in r for r in verdict["reasons"])
    grown = performance(house, "2026-12-10T19:30")
    assert animals.check_appearance(house, "ENGP", int(grown["id"]))["ok"]
    # Maximum working age.
    animals.register_animal(
        house,
        ACTOR,
        code="sage",
        name="Sage",
        species="Cat",
        category="cat",
        born_on="2016-09-01",
        weight_grams=5_000,
        microchip="CHIP-7",
        max_age_years=10,
    )
    animals.record_vet_check(
        house,
        ACTOR,
        "SAGE",
        checked_on="2026-01-05",
        vet_name="Dr Vet",
        expires_on="2027-01-05",
    )
    animals.end_placement(house, ACTOR, "PUP", to_on="2026-08-02")
    animals.place_animal(house, ACTOR, "SAGE", "KEN1", from_on="2026-08-03")
    animals.create_engagement(
        house,
        ACTOR,
        code="engs",
        animal_code="SAGE",
        production_code="HAMLET",
        handler_code="H1",
        starts_on="2026-09-01",
        ends_on="2026-09-30",
        fee_cents=6_000,
    )
    animals.activate_engagement(house, ACTOR, "ENGS", on="2026-08-15")
    perf = performance(house, "2026-09-15T19:30")
    verdict = animals.check_appearance(house, "ENGS", int(perf["id"]))
    assert not verdict["ok"] and any("working-age" in r for r in verdict["reasons"])


def test_cancellation_fee_tiers_and_refusal(house: sqlite3.Connection) -> None:
    # A week's notice: free. Fee 150.00, contracted rate 50%.
    early = schedule(house, "2026-09-20T19:30")
    decided = animals.decide_appearance(
        house,
        ACTOR,
        int(early["id"]),
        "cancelled",
        at="2026-09-10T10:00",
        note="Scene cut",
    )
    assert decided["fee_due_cents"] == 0
    # Inside a week but over 48h: half the rate, 25% of the fee.
    mid = schedule(house, "2026-09-21T19:30")
    decided = animals.decide_appearance(
        house,
        ACTOR,
        int(mid["id"]),
        "cancelled",
        at="2026-09-18T10:00",
        note="Scene cut",
    )
    assert decided["fee_due_cents"] == 3_750
    # Inside 48h: the full 50%.
    late = schedule(house, "2026-09-22T19:30")
    decided = animals.decide_appearance(
        house,
        ACTOR,
        int(late["id"]),
        "cancelled",
        at="2026-09-21T20:00",
        note="Scene cut",
    )
    assert decided["fee_due_cents"] == 7_500
    # A refusal is a welfare call and earns nothing.
    refused = schedule(house, "2026-09-23T19:30")
    decided = animals.decide_appearance(
        house,
        ACTOR,
        int(refused["id"]),
        "refused",
        at="2026-09-23T19:00",
        note="Would not settle; handler called it",
    )
    assert decided["fee_due_cents"] == 0
    with pytest.raises(StateError):  # already decided
        animals.decide_appearance(
            house,
            ACTOR,
            int(refused["id"]),
            "cancelled",
            at="2026-09-23T20:00",
            note="Again",
        )
    engagement = animals.get_engagement(house, "ENG1")
    assert engagement["appearances_cancelled"] == 3
    assert engagement["fees_due_cents"] == 11_250


def test_engagement_lifecycle_exclusive_and_cap(house: sqlite3.Connection) -> None:
    with pytest.raises(StateError):  # already active
        animals.activate_engagement(house, ACTOR, "ENG1", on="2026-08-16")
    appearance = schedule(house, "2026-09-10T19:30")
    with pytest.raises(StateError):  # upcoming appearances block completion
        animals.complete_engagement(house, ACTOR, "ENG1", on="2026-09-11")
    animals.decide_appearance(
        house,
        ACTOR,
        int(appearance["id"]),
        "cancelled",
        at="2026-08-20T10:00",
        note="Scene cut",
    )
    assert (
        animals.complete_engagement(house, ACTOR, "ENG1", on="2026-10-01")["status"] == "completed"
    )
    # Exclusivity cuts both ways.
    animals.create_engagement(
        house,
        ACTOR,
        code="engx",
        animal_code="REX",
        production_code="HAMLET",
        handler_code="H1",
        starts_on="2026-10-01",
        ends_on="2026-10-31",
        fee_cents=15_000,
        exclusive=True,
    )
    animals.activate_engagement(house, ACTOR, "ENGX", on="2026-09-01")
    animals.create_engagement(
        house,
        ACTOR,
        code="engy",
        animal_code="REX",
        production_code="MACBETH",
        handler_code="H1",
        starts_on="2026-10-15",
        ends_on="2026-11-15",
        fee_cents=12_000,
    )
    with pytest.raises(StateError) as excinfo:
        animals.activate_engagement(house, ACTOR, "ENGY", on="2026-09-02")
    assert "exclusive" in str(excinfo.value)
    # Contracted cap.
    animals.cancel_engagement(
        house, ACTOR, "ENGX", at="2026-09-03T10:00", note="Production postponed"
    )
    animals.create_engagement(
        house,
        ACTOR,
        code="engc",
        animal_code="REX",
        production_code="HAMLET",
        handler_code="H1",
        starts_on="2026-11-01",
        ends_on="2026-11-30",
        fee_cents=15_000,
        contracted_appearances=1,
    )
    animals.activate_engagement(house, ACTOR, "ENGC", on="2026-09-04")
    first = performance(house, "2026-11-10T19:30")
    animals.schedule_appearance(house, ACTOR, "ENGC", int(first["id"]))
    second = performance(house, "2026-11-12T19:30")
    verdict = animals.check_appearance(house, "ENGC", int(second["id"]))
    assert not verdict["ok"] and any("contracted" in r for r in verdict["reasons"])
    # Cancelling an engagement cancels upcoming appearances at the
    # tiered fee (inside 48h here: 50% of 150.00).
    cancelled = animals.cancel_engagement(
        house, ACTOR, "ENGC", at="2026-11-09T20:00", note="Run curtailed"
    )
    assert cancelled["status"] == "cancelled"
    assert cancelled["fees_due_cents"] == 7_500
    assert animals.list_appearances(house, engagement_code="ENGC")[0]["status"] == "cancelled"
    with pytest.raises(StateError):
        animals.cancel_engagement(house, ACTOR, "ENGC", at="2026-11-10T10:00", note="Again")
    assert len(animals.list_engagements(house, animal_code="REX")) == 4


def test_incident_suspension_and_vet_clearance(house: sqlite3.Connection) -> None:
    appearance = schedule(house, "2026-09-10T19:30")
    incident = animals.record_incident(
        house,
        ACTOR,
        "REX",
        kind="injury",
        severity="major",
        occurred_at="2026-09-10T20:00",
        description="Cut paw on a set edge",
        appearance_id=int(appearance["id"]),
    )
    assert animals.get_animal(house, "REX")["status"] == "suspended"
    assert animals.get_animal(house, "REX")["open_incidents"] == 1
    # Sign-off and new scheduling are both blocked while suspended.
    with pytest.raises(StateError):
        animals.sign_off_appearance(
            house,
            ACTOR,
            int(appearance["id"]),
            handler_code="H1",
            at="2026-09-10T18:00",
        )
    perf = performance(house, "2026-09-14T19:30")
    verdict = animals.check_appearance(house, "ENG1", int(perf["id"]))
    assert not verdict["ok"] and any("open incidents" in r for r in verdict["reasons"])
    # Injury needs a fit vet check dated after the incident.
    with pytest.raises(StateError) as excinfo:
        animals.advance_incident(
            house,
            OTHER,
            int(incident["id"]),
            outcome="closed",
            on="2026-09-12",
            cleared_by="Dr Vet",
            note="Healed",
        )
    assert "vet check" in str(excinfo.value)
    animals.record_vet_check(
        house,
        ACTOR,
        "REX",
        checked_on="2026-09-12",
        vet_name="Dr Vet",
        kind="post_incident",
        expires_on="2027-03-12",
    )
    # The fit check alone does not lift an incident suspension.
    assert animals.get_animal(house, "REX")["status"] == "suspended"
    with pytest.raises(StateError):  # reporter cannot close it
        animals.advance_incident(
            house,
            ACTOR,
            int(incident["id"]),
            outcome="closed",
            on="2026-09-12",
            cleared_by="Dr Vet",
            note="Healed",
        )
    with pytest.raises(StateError):  # nor clear it
        animals.advance_incident(
            house,
            OTHER,
            int(incident["id"]),
            outcome="closed",
            on="2026-09-12",
            cleared_by=ACTOR,
            note="Healed",
        )
    animals.advance_incident(
        house,
        OTHER,
        int(incident["id"]),
        outcome="under_investigation",
        on="2026-09-12",
    )
    closed = animals.advance_incident(
        house,
        OTHER,
        int(incident["id"]),
        outcome="closed",
        on="2026-09-13",
        cleared_by="Dr Vet",
        note="Paw healed; set edge padded",
    )
    assert closed["status"] == "closed"
    assert animals.get_animal(house, "REX")["status"] == "active"
    with pytest.raises(StateError):  # closed is terminal
        animals.advance_incident(
            house,
            OTHER,
            int(incident["id"]),
            outcome="closed",
            on="2026-09-14",
            cleared_by="Dr Vet",
            note="Again",
        )
    assert len(animals.list_incidents(house, animal_code="REX", kind="injury")) == 1


def test_incident_close_with_expired_vet_stays_suspended(
    house: sqlite3.Connection,
) -> None:
    incident = animals.record_incident(
        house,
        ACTOR,
        "REX",
        kind="escape",
        occurred_at="2026-09-10T20:00",
        description="Slipped the lead at the stage door",
    )
    # Escape needs no vet clearance, but the vet check lapses
    # (2027-01-05) before the incident closes.
    animals.advance_incident(
        house,
        OTHER,
        int(incident["id"]),
        outcome="closed",
        on="2027-02-01",
        cleared_by="Hana One",
        note="Lead and gate procedure changed",
    )
    assert animals.get_animal(house, "REX")["status"] == "suspended"
    animals.record_vet_check(
        house,
        ACTOR,
        "REX",
        checked_on="2027-02-02",
        vet_name="Dr Vet",
        expires_on="2027-08-02",
    )
    assert animals.get_animal(house, "REX")["status"] == "active"
    with pytest.raises(ValidationError):  # appearance must be the animal's
        animals.register_animal(
            house,
            ACTOR,
            code="fido",
            name="Fido",
            species="Dog",
            category="dog",
            microchip="CHIP-2",
        )
        appearance = schedule(house, "2026-09-14T19:30")
        animals.record_incident(
            house,
            ACTOR,
            "FIDO",
            kind="refusal",
            occurred_at="2026-09-14T19:00",
            description="Would not go on",
            appearance_id=int(appearance["id"]),
        )


def test_transport_moves_placement(house: sqlite3.Connection) -> None:
    animals.create_housing(
        house, ACTOR, code="kena", name="Annex kennels", venue_code="ANNEX", capacity=1
    )
    appearance = schedule(house, "2026-09-10T19:30")
    # Transport may not overlap a live appearance.
    with pytest.raises(StateError):
        animals.schedule_transport(
            house,
            ACTOR,
            "REX",
            handler_code="H1",
            depart_at="2026-09-10T19:00",
            arrive_at="2026-09-10T21:00",
            to_housing_code="KENA",
        )
    transport = animals.schedule_transport(
        house,
        ACTOR,
        "REX",
        handler_code="H1",
        depart_at="2026-09-11T09:00",
        arrive_at="2026-09-11T11:00",
        to_housing_code="KENA",
        vehicle="Animal van",
        cost_cents=12_000,
    )
    assert transport["from_housing_code"] == "KEN1"
    assert transport["to_venue_code"] == "ANNEX"
    with pytest.raises(StateError):  # overlapping transport
        animals.schedule_transport(
            house,
            ACTOR,
            "REX",
            handler_code="H1",
            depart_at="2026-09-11T10:00",
            arrive_at="2026-09-11T12:00",
            to_venue_code="GRAND",
        )
    animals.depart_transport(house, ACTOR, int(transport["id"]), at="2026-09-11T09:05")
    arrived = animals.arrive_transport(house, ACTOR, int(transport["id"]), at="2026-09-11T11:40")
    assert arrived["status"] == "arrived" and arrived["late_minutes"] == 40
    animal = animals.get_animal(house, "REX")
    assert animal["housing_code"] == "KENA" and animal["venue_code"] == "ANNEX"
    placements = animals.list_placements(house, animal_code="REX")
    assert placements[0]["to_on"] == "2026-09-10"
    assert placements[1]["from_on"] == "2026-09-11" and placements[1]["to_on"] is None
    # Now housed at the Annex, a Grand appearance is refused and an
    # Annex (Macbeth) appearance passes once engaged there.
    perf = performance(house, "2026-09-14T19:30")
    verdict = animals.check_appearance(house, "ENG1", int(perf["id"]))
    assert not verdict["ok"] and any("housed at ANNEX" in r for r in verdict["reasons"])
    animals.create_engagement(
        house,
        ACTOR,
        code="engm",
        animal_code="REX",
        production_code="MACBETH",
        handler_code="H1",
        starts_on="2026-09-01",
        ends_on="2026-09-30",
        fee_cents=12_000,
    )
    animals.activate_engagement(house, ACTOR, "ENGM", on="2026-09-11")
    annex_perf = performance(
        house, "2026-09-15T19:30", production="MACBETH", venue="ANNEX", stage="STUDIO"
    )
    assert animals.check_appearance(house, "ENGM", int(annex_perf["id"]))["ok"]
    assert appearance["status"] == "scheduled"
    assert len(animals.list_transports(house, animal_code="REX", status="arrived")) == 1


def test_transport_destination_gates_and_cancel(house: sqlite3.Connection) -> None:
    animals.create_housing(
        house,
        ACTOR,
        code="kena",
        name="Annex kennels",
        venue_code="ANNEX",
        capacity=1,
        categories=("cat",),
    )
    with pytest.raises(StateError) as excinfo:  # dogs not taken
        animals.schedule_transport(
            house,
            ACTOR,
            "REX",
            handler_code="H1",
            depart_at="2026-09-11T09:00",
            arrive_at="2026-09-11T11:00",
            to_housing_code="KENA",
        )
    assert "cat" in str(excinfo.value)
    with pytest.raises(ValidationError):  # destination required
        animals.schedule_transport(
            house,
            ACTOR,
            "REX",
            handler_code="H1",
            depart_at="2026-09-11T09:00",
            arrive_at="2026-09-11T11:00",
        )
    with pytest.raises(ValidationError):  # housing/venue mismatch
        animals.schedule_transport(
            house,
            ACTOR,
            "REX",
            handler_code="H1",
            depart_at="2026-09-11T09:00",
            arrive_at="2026-09-11T11:00",
            to_housing_code="KENA",
            to_venue_code="GRAND",
        )
    # Capacity is re-checked on arrival: the place can be taken meanwhile.
    animals.create_housing(
        house, ACTOR, code="kenb", name="Annex stables", venue_code="ANNEX", capacity=1
    )
    transport = animals.schedule_transport(
        house,
        ACTOR,
        "REX",
        handler_code="H1",
        depart_at="2026-09-11T09:00",
        arrive_at="2026-09-11T11:00",
        to_housing_code="KENB",
    )
    animals.register_animal(
        house,
        ACTOR,
        code="fido",
        name="Fido",
        species="Dog",
        category="dog",
        born_on="2023-01-01",
        weight_grams=10_000,
        microchip="CHIP-2",
    )
    animals.place_animal(house, ACTOR, "FIDO", "KENB", from_on="2026-09-11")
    with pytest.raises(StateError) as excinfo:
        animals.arrive_transport(house, ACTOR, int(transport["id"]), at="2026-09-11T11:00")
    assert "full" in str(excinfo.value)
    cancelled = animals.cancel_transport(
        house, ACTOR, int(transport["id"]), note="No place at the Annex"
    )
    assert cancelled["status"] == "cancelled"
    with pytest.raises(StateError):
        animals.depart_transport(house, ACTOR, int(transport["id"]), at="2026-09-11T12:00")
    # A venue-only transport ends the placement on arrival.
    animals.end_placement(house, ACTOR, "FIDO", to_on="2026-09-12")
    home = animals.schedule_transport(
        house,
        ACTOR,
        "REX",
        handler_code="H1",
        depart_at="2026-09-20T09:00",
        arrive_at="2026-09-20T12:00",
        to_venue_code="ANNEX",
        vehicle="Owner's car",
    )
    animals.arrive_transport(house, ACTOR, int(home["id"]), at="2026-09-20T11:30")
    assert animals.get_animal(house, "REX")["housing_code"] is None


def test_retirement_and_death(house: sqlite3.Connection) -> None:
    appearance = schedule(house, "2026-09-10T19:30")
    with pytest.raises(StateError):  # upcoming appearance blocks retirement
        animals.retire_animal(house, ACTOR, "REX", on="2026-09-01", note="Age")
    animals.decide_appearance(
        house,
        ACTOR,
        int(appearance["id"]),
        "cancelled",
        at="2026-08-20T10:00",
        note="Scene cut",
    )
    with pytest.raises(StateError):  # active engagement blocks it too
        animals.retire_animal(house, ACTOR, "REX", on="2026-09-01", note="Age")
    animals.complete_engagement(house, ACTOR, "ENG1", on="2026-10-01")
    retired = animals.retire_animal(
        house, ACTOR, "REX", on="2026-10-02", note="Retired to the owner"
    )
    assert retired["status"] == "retired" and retired["housing_code"] is None
    with pytest.raises(StateError):
        animals.retire_animal(house, ACTOR, "REX", on="2026-10-03", note="Again")
    with pytest.raises(StateError):
        animals.record_vet_check(house, ACTOR, "REX", checked_on="2026-10-03", vet_name="Dr Vet")
    # Death cancels everything upcoming with no fee due.
    animals.register_animal(
        house,
        ACTOR,
        code="fido",
        name="Fido",
        species="Dog",
        category="dog",
        born_on="2023-01-01",
        weight_grams=10_000,
        microchip="CHIP-2",
    )
    animals.record_vet_check(
        house,
        ACTOR,
        "FIDO",
        checked_on="2026-01-05",
        vet_name="Dr Vet",
        expires_on="2027-01-05",
    )
    animals.place_animal(house, ACTOR, "FIDO", "KEN1", from_on="2026-08-01")
    animals.create_engagement(
        house,
        ACTOR,
        code="engf",
        animal_code="FIDO",
        production_code="HAMLET",
        handler_code="H1",
        starts_on="2026-09-01",
        ends_on="2026-09-30",
        fee_cents=10_000,
    )
    animals.activate_engagement(house, ACTOR, "ENGF", on="2026-08-15")
    perf = performance(house, "2026-09-14T19:30")
    booked = animals.schedule_appearance(house, ACTOR, "ENGF", int(perf["id"]))
    transport = animals.schedule_transport(
        house,
        ACTOR,
        "FIDO",
        handler_code="H1",
        depart_at="2026-09-20T09:00",
        arrive_at="2026-09-20T11:00",
        to_venue_code="ANNEX",
    )
    deceased = animals.record_death(house, ACTOR, "FIDO", on="2026-09-12", cause="Sudden illness")
    assert deceased["status"] == "deceased"
    assert deceased["appearances_cancelled"] == 1
    assert deceased["housing_code"] is None
    assert animals.get_appearance(house, int(booked["id"]))["fee_due_cents"] == 0
    assert animals.get_engagement(house, "ENGF")["status"] == "cancelled"
    assert animals.list_transports(house, animal_code="FIDO")[0]["id"] == transport["id"]
    assert animals.list_transports(house, animal_code="FIDO")[0]["status"] == "cancelled"
    with pytest.raises(StateError):
        animals.record_death(house, ACTOR, "FIDO", on="2026-09-13", cause="Again")


def test_reports(house: sqlite3.Connection) -> None:
    first = schedule(house, "2026-09-10T19:30")
    animals.sign_off_appearance(
        house, ACTOR, int(first["id"]), handler_code="H1", at="2026-09-10T18:00"
    )
    animals.perform_appearance(house, ACTOR, int(first["id"]), at="2026-09-10T20:00")
    schedule(house, "2026-09-11T19:30")
    cancelled = schedule(house, "2026-09-12T19:30")
    animals.decide_appearance(
        house,
        ACTOR,
        int(cancelled["id"]),
        "cancelled",
        at="2026-09-11T20:00",
        note="Scene cut",
    )
    load = animals.load_report(house, from_on="2026-09-01", to_on="2026-09-30")
    rex = next(row for row in load if row["animal_code"] == "REX")
    assert rex["appearances"] == 2 and rex["performed"] == 1
    assert rex["working_days"] == 2 and rex["longest_run_days"] == 2
    assert rex["fees_earned_cents"] == 15_000
    assert rex["fees_scheduled_cents"] == 15_000
    assert rex["cancellation_fees_cents"] == 7_500
    with pytest.raises(ValidationError):
        animals.load_report(house, from_on="2026-09-30", to_on="2026-09-01")
    fees = animals.fee_report(house)
    assert fees[0]["production_code"] == "HAMLET"
    assert fees[0]["animals"] == 1 and fees[0]["performed"] == 1
    assert fees[0]["fees_due_cents"] == 22_500
    assert fees[0]["fees_scheduled_cents"] == 15_000
    horizon = animals.welfare_horizon(house, on="2026-12-01", within_days=60)
    kinds = {(entry["kind"], entry["label"]) for entry in horizon}
    assert ("vet_check", "REX") in kinds
    assert ("housing_inspection", "KEN1") in kinds  # due 2022-07-11, overdue
    vet_entry = next(e for e in horizon if e["kind"] == "vet_check")
    assert vet_entry["expires_on"] == "2027-01-05" and not vet_entry["expired"]
    incident = animals.record_incident(
        house,
        ACTOR,
        "REX",
        kind="audience_contact",
        severity="major",
        occurred_at="2026-09-11T20:30",
        description="Licked a front-row patron",
    )
    open_rows = animals.open_incidents_report(house, on="2026-09-21")
    assert open_rows[0]["incident_id"] == incident["id"]
    assert open_rows[0]["days_open"] == 10
    assert open_rows[0]["needs_vet_clearance"] is False
    occupancy = animals.occupancy_report(house)
    ken1 = next(row for row in occupancy if row["housing_code"] == "KEN1")
    assert ken1["occupants"] == 1 and ken1["animals"] == ["REX"]
    history = animals.animal_history(house, "REX")
    assert history["animal"]["code"] == "REX"
    assert len(history["appearances"]) == 3
    assert len(history["incidents"]) == 1
    assert len(history["vet_checks"]) == 1
    assert len(history["placements"]) == 1
    assert len(history["engagements"]) == 1


def test_cli_end_to_end(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("venue", "add", "annex", "Annex Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main House") == 0
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-09-10T19:30") == 0
    assert (
        run(
            "animals",
            "handler-add",
            "h1",
            "Hana One",
            "LIC-H1",
            "2026-01-01",
            "2028-01-01",
        )
        == 0
    )
    assert run("animals", "handler-list") == 0
    assert run("animals", "handler-show", "H1") == 0
    assert (
        run(
            "animals",
            "housing-add",
            "ken1",
            "Stage-door kennels",
            "GRAND",
            "--capacity",
            "2",
            "--max-weight-grams",
            "40000",
            "--category",
            "dog",
            "--category",
            "cat",
        )
        == 0
    )
    assert (
        run(
            "animals",
            "housing-inspect",
            "KEN1",
            "2026-01-10",
            "pass",
            "--inspector",
            "Licensing",
        )
        == 0
    )
    assert run("animals", "housing-list") == 0
    assert run("animals", "housing-show", "KEN1") == 0
    assert run("animals", "housing-inspections", "KEN1") == 0
    assert (
        run(
            "animals",
            "animal-add",
            "rex",
            "Rex",
            "Dog",
            "dog",
            "--born-on",
            "2022-01-01",
            "--weight-grams",
            "20000",
            "--microchip",
            "CHIP-1",
            "--handler",
            "H1",
            "--owner",
            "Omar Owner",
        )
        == 0
    )
    assert run("animals", "animal-list") == 0
    assert run("animals", "animal-show", "REX") == 0
    assert (
        run(
            "animals",
            "vet-record",
            "REX",
            "2026-01-05",
            "--vet",
            "Dr Vet",
            "--expires-on",
            "2027-01-05",
            "--cost",
            "80",
        )
        == 0
    )
    assert run("animals", "vet-list", "REX") == 0
    assert run("animals", "place", "REX", "KEN1", "2026-08-01") == 0
    assert run("animals", "placement-list", "--open-only") == 0
    assert (
        run(
            "animals",
            "engagement-add",
            "eng1",
            "REX",
            "HAMLET",
            "H1",
            "2026-09-01",
            "2026-09-30",
            "--fee",
            "150",
            "--cancel-fee-percent",
            "50",
        )
        == 0
    )
    assert run("animals", "engagement-activate", "ENG1", "2026-08-15") == 0
    assert run("animals", "engagement-list") == 0
    assert run("animals", "engagement-show", "ENG1") == 0
    assert run("animals", "check", "ENG1", "1") == 0
    assert run("animals", "appearance-schedule", "ENG1", "1") == 0
    # The same performance again: check answers no with exit 1.
    assert run("animals", "check", "ENG1", "1") == 1
    assert run("animals", "appearance-list", "--animal", "REX") == 0
    assert run("animals", "appearance-show", "1") == 0
    # Failed sign-off exits 1 but is recorded.
    assert (
        run(
            "animals",
            "signoff",
            "1",
            "2026-09-10T18:00",
            "--handler",
            "H1",
            "--not-rested",
        )
        == 1
    )
    assert run("animals", "signoff", "1", "2026-09-10T18:30", "--handler", "H1") == 0
    assert run("animals", "signoff-list", "1") == 0
    assert run("animals", "perform", "1", "2026-09-10T20:00") == 0
    assert run("animals", "load", "2026-09-01", "2026-09-30") == 0
    assert run("animals", "fees") == 0
    assert run("animals", "horizon", "2026-12-01") == 0
    assert run("animals", "occupancy") == 0
    assert run("animals", "history", "REX") == 0
    assert (
        run(
            "animals",
            "incident-record",
            "REX",
            "escape",
            "2026-09-10T21:00",
            "--description",
            "Slipped the lead",
        )
        == 0
    )
    assert run("animals", "incident-list") == 0
    assert run("animals", "open-incidents", "2026-09-20") == 0
    assert (
        run(
            "animals",
            "incident-advance",
            "1",
            "closed",
            "2026-09-12",
            "--cleared-by",
            "Hana One",
            "--note",
            "Gate procedure changed",
            actor=OTHER,
        )
        == 0
    )
    assert (
        run(
            "animals",
            "transport-schedule",
            "REX",
            "2026-09-20T09:00",
            "2026-09-20T11:00",
            "--handler",
            "H1",
            "--to-venue",
            "ANNEX",
            "--cost",
            "120",
        )
        == 0
    )
    assert run("animals", "transport-depart", "1", "2026-09-20T09:05") == 0
    assert run("animals", "transport-arrive", "1", "2026-09-20T11:10") == 0
    assert run("animals", "transport-list", "--animal", "REX") == 0
    assert run("animals", "animal-weight", "REX", "21000", "2026-09-21") == 0
    assert run("animals", "engagement-complete", "ENG1", "2026-10-01") == 0
    assert run("animals", "animal-retire", "REX", "2026-10-02", "--note", "Retired home") == 0
    # Mutations still demand an actor.
    assert (
        run(
            "animals",
            "handler-status",
            "H1",
            "suspended",
            "2026-10-03",
            "--note",
            "Review",
            actor=None,
        )
        == 2
    )
    capsys.readouterr()


def test_cli_json_and_exit_codes(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert (
        run(
            "animals",
            "handler-add",
            "h1",
            "Hana One",
            "LIC-H1",
            "2026-01-01",
            "2028-01-01",
        )
        == 0
    )
    capsys.readouterr()
    assert run("--json", "animals", "handler-show", "H1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "H1" and payload["scope"] == "all"
    assert run("animals", "animal-show", "NOPE") == 1
    capsys.readouterr()


def test_migration_from_schema_58(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 58:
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
        assert current_version(conn) == SCHEMA_VERSION >= 59
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "animal_handlers",
            "animal_housing",
            "animal_housing_inspections",
            "stage_animals",
            "animal_vet_checks",
            "animal_placements",
            "animal_engagements",
            "animal_appearances",
            "animal_signoffs",
            "animal_incidents",
            "animal_transports",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()
