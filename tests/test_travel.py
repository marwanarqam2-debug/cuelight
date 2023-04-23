"""Company travel: manifests, rooming splits, per-diem accrual."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import people, travel
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    for code in ("actor1", "actor2", "actor3"):
        people.add_person(
            conn,
            ACTOR,
            code=code,
            name=code.title(),
            email=f"{code}@example.com",
            disciplines=("actor",),
        )
    travel.add_trip(
        conn,
        ACTOR,
        "HAMLET",
        code="tour-1",
        purpose="Bristol week",
        starts_on="2026-11-02",
        ends_on="2026-11-06",
        per_diem_cents=4_000,
    )
    return conn


def leg(conn: sqlite3.Connection, code: str = "out", **kw: object) -> None:
    defaults: dict[str, object] = {
        "mode": "rail",
        "from_place": "London",
        "to_place": "Bristol",
        "departs_at": "2026-11-02T09:00",
        "arrives_at": "2026-11-02T11:00",
        "capacity": 2,
        "fare_cents": 5_500,
    }
    defaults.update(kw)
    travel.add_leg(conn, ACTOR, "HAMLET", "TOUR-1", code=code, **defaults)  # type: ignore[arg-type]


def test_trip_lifecycle_guards(house: sqlite3.Connection) -> None:
    with pytest.raises(StateError) as exc:
        travel.set_trip_status(house, ACTOR, "HAMLET", "TOUR-1", "confirmed")
    assert exc.value.code == "trip_empty"
    with pytest.raises(ValidationError):
        travel.add_trip(
            house,
            ACTOR,
            "HAMLET",
            code="bad",
            purpose="x",
            starts_on="2026-11-06",
            ends_on="2026-11-02",
        )
    leg(house)
    travel.add_passenger(house, ACTOR, "HAMLET", "TOUR-1", "OUT", "ACTOR1")
    travel.set_trip_status(house, ACTOR, "HAMLET", "TOUR-1", "confirmed")
    with pytest.raises(StateError) as exc:
        travel.set_trip_status(house, ACTOR, "HAMLET", "TOUR-1", "completed")
    assert exc.value.code == "passengers_unaccounted"
    travel.set_passenger_status(house, ACTOR, "HAMLET", "TOUR-1", "OUT", "ACTOR1", "checked_in")
    done = travel.set_trip_status(house, ACTOR, "HAMLET", "TOUR-1", "completed")
    assert done["status"] == "completed"
    with pytest.raises(StateError):
        leg(house, "late")


def test_manifest_capacity_and_clash(house: sqlite3.Connection) -> None:
    leg(house)
    travel.add_passenger(house, ACTOR, "HAMLET", "TOUR-1", "OUT", "ACTOR1", seat="4A")
    with pytest.raises(ConflictError) as exc:
        travel.add_passenger(house, ACTOR, "HAMLET", "TOUR-1", "OUT", "ACTOR1")
    assert exc.value.code == "passenger_exists"
    travel.add_passenger(house, ACTOR, "HAMLET", "TOUR-1", "OUT", "ACTOR2")
    with pytest.raises(ConflictError) as exc:
        travel.add_passenger(house, ACTOR, "HAMLET", "TOUR-1", "OUT", "ACTOR3")
    assert exc.value.code == "leg_full"
    leg(
        house,
        "coach",
        mode="coach",
        departs_at="2026-11-02T10:00",
        arrives_at="2026-11-02T13:00",
        capacity=0,
    )
    with pytest.raises(ConflictError) as exc:
        travel.add_passenger(house, ACTOR, "HAMLET", "TOUR-1", "COACH", "ACTOR1")
    assert exc.value.code == "passenger_clash"
    manifest = travel.manifest(house, "HAMLET", "TOUR-1", "OUT")
    assert manifest["passenger_count"] == 2
    assert manifest["fares_cents"] == 11_000
    travel.set_passenger_status(house, ACTOR, "HAMLET", "TOUR-1", "OUT", "ACTOR2", "cancelled")
    manifest = travel.manifest(house, "HAMLET", "TOUR-1", "OUT")
    assert manifest["fares_cents"] == 5_500


def lodging(house: sqlite3.Connection) -> None:
    travel.add_lodging(
        house,
        ACTOR,
        "HAMLET",
        "TOUR-1",
        code="hotel",
        hotel="Grand Hotel",
        checkin_on="2026-11-02",
        checkout_on="2026-11-05",
    )
    travel.add_room(
        house,
        ACTOR,
        "HAMLET",
        "TOUR-1",
        "HOTEL",
        code="101",
        capacity=2,
        nightly_cents=10_001,
    )
    travel.add_room(
        house,
        ACTOR,
        "HAMLET",
        "TOUR-1",
        "HOTEL",
        code="102",
        capacity=1,
        nightly_cents=8_000,
        room_type="single",
    )


def test_rooming_rules_and_split(house: sqlite3.Connection) -> None:
    lodging(house)
    travel.assign_room(house, ACTOR, "HAMLET", "TOUR-1", "HOTEL", "101", "ACTOR1")
    travel.assign_room(house, ACTOR, "HAMLET", "TOUR-1", "HOTEL", "101", "ACTOR2")
    with pytest.raises(ConflictError) as exc:
        travel.assign_room(house, ACTOR, "HAMLET", "TOUR-1", "HOTEL", "101", "ACTOR3")
    assert exc.value.code == "room_full"
    with pytest.raises(ConflictError) as exc:
        travel.assign_room(house, ACTOR, "HAMLET", "TOUR-1", "HOTEL", "102", "ACTOR1")
    assert exc.value.code == "person_double_roomed"
    with pytest.raises(ValidationError):
        travel.assign_room(
            house,
            ACTOR,
            "HAMLET",
            "TOUR-1",
            "HOTEL",
            "102",
            "ACTOR3",
            from_on="2026-11-01",
        )
    # Actor3 joins for the last night only, in the single.
    travel.assign_room(
        house,
        ACTOR,
        "HAMLET",
        "TOUR-1",
        "HOTEL",
        "102",
        "ACTOR3",
        from_on="2026-11-04",
        to_on="2026-11-05",
    )
    rooming = travel.rooming_list(house, "HAMLET", "TOUR-1", "HOTEL")
    assert rooming["nights"] == 3
    # 101 occupied all 3 nights; 102 only the last.
    assert rooming["total_cents"] == 3 * 10_001 + 8_000
    # 10001 split two ways: 5001 + 5000 per night, remainder to first code.
    assert rooming["shares_cents"]["ACTOR1"] == 3 * 5_001
    assert rooming["shares_cents"]["ACTOR2"] == 3 * 5_000
    assert rooming["shares_cents"]["ACTOR3"] == 8_000
    assert sum(rooming["shares_cents"].values()) == rooming["total_cents"]


def test_per_diem_accrual_and_payment_bound(house: sqlite3.Connection) -> None:
    leg(house)
    leg(
        house,
        "back",
        from_place="Bristol",
        to_place="London",
        departs_at="2026-11-05T18:00",
        arrives_at="2026-11-05T20:00",
    )
    lodging(house)
    for code in ("ACTOR1", "ACTOR2"):
        travel.add_passenger(house, ACTOR, "HAMLET", "TOUR-1", "OUT", code)
        travel.add_passenger(house, ACTOR, "HAMLET", "TOUR-1", "BACK", code)
    travel.assign_room(house, ACTOR, "HAMLET", "TOUR-1", "HOTEL", "101", "ACTOR1")
    travel.assign_room(house, ACTOR, "HAMLET", "TOUR-1", "HOTEL", "101", "ACTOR2")
    # Present 2nd..5th = 4 days: half + full + full + half = 3 x 4000.
    report = travel.trip_report(house, "HAMLET", "TOUR-1")
    by_person = {r["person_code"]: r for r in report["per_diem"]}
    assert by_person["ACTOR1"]["accrued_cents"] == 12_000
    assert report["fares_cents"] == 4 * 5_500
    paid = travel.pay_per_diem(
        house,
        ACTOR,
        "HAMLET",
        "TOUR-1",
        "ACTOR1",
        amount_cents=5_000,
        paid_on="2026-11-03",
    )
    assert paid["balance_cents"] == 7_000
    with pytest.raises(ConflictError) as exc:
        travel.pay_per_diem(
            house,
            ACTOR,
            "HAMLET",
            "TOUR-1",
            "ACTOR1",
            amount_cents=7_001,
            paid_on="2026-11-04",
        )
    assert exc.value.code == "per_diem_overpay"
    with pytest.raises(ConflictError):
        travel.pay_per_diem(
            house,
            ACTOR,
            "HAMLET",
            "TOUR-1",
            "ACTOR3",
            amount_cents=1,
            paid_on="2026-11-04",
        )


def test_migration_from_schema_36(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 36:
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
        assert current_version(conn) == SCHEMA_VERSION >= 37
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "trips",
            "travel_legs",
            "leg_passengers",
            "lodging_blocks",
            "lodging_rooms",
            "room_assignments",
            "per_diem_payments",
        } <= tables
    finally:
        conn.close()


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("person", "add", "ACTOR1", "Actor One", "actor1@example.com") == 0
    assert (
        run(
            "travel",
            "trip",
            "HAMLET",
            "TOUR-1",
            "Bristol week",
            "2026-11-02",
            "2026-11-06",
            "--per-diem",
            "40.00",
        )
        == 0
    )
    assert run("travel", "trips", "HAMLET") == 0
    assert (
        run(
            "travel",
            "leg",
            "HAMLET",
            "TOUR-1",
            "OUT",
            "rail",
            "London",
            "Bristol",
            "2026-11-02T09:00",
            "2026-11-02T11:00",
            "--capacity",
            "20",
            "--fare",
            "55.00",
        )
        == 0
    )
    assert run("travel", "passenger", "HAMLET", "TOUR-1", "OUT", "ACTOR1") == 0
    assert run("travel", "manifest", "HAMLET", "TOUR-1", "OUT") == 0
    assert (
        run(
            "travel",
            "lodging",
            "HAMLET",
            "TOUR-1",
            "HOTEL",
            "Grand Hotel",
            "2026-11-02",
            "2026-11-05",
        )
        == 0
    )
    assert run("travel", "room", "HAMLET", "TOUR-1", "HOTEL", "101", "2", "100.01") == 0
    assert run("travel", "assign", "HAMLET", "TOUR-1", "HOTEL", "101", "ACTOR1") == 0
    assert run("travel", "rooming", "HAMLET", "TOUR-1", "HOTEL") == 0
    assert run("travel", "trip-status", "HAMLET", "TOUR-1", "confirmed") == 0
    assert (
        run(
            "travel",
            "passenger-status",
            "HAMLET",
            "TOUR-1",
            "OUT",
            "ACTOR1",
            "checked_in",
        )
        == 0
    )
    assert (
        run(
            "travel",
            "per-diem",
            "HAMLET",
            "TOUR-1",
            "ACTOR1",
            "10.00",
            "--paid-on",
            "2026-11-03",
        )
        == 0
    )
    assert run("travel", "report", "HAMLET", "TOUR-1") == 0
    capsys.readouterr()
