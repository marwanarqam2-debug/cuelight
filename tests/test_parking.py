"""Parking: tariffs, permits, capacity, enforcement, EV charging."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from cuelight import parking, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    parking.create_lot(
        conn,
        ACTOR,
        code="main",
        venue_code="GRAND",
        name="Main car park",
        capacities={"standard": 3, "accessible": 1, "ev": 2, "coach": 1, "staff": 1},
        hourly_cents=250,
        daily_cap_cents=1500,
        event_flat_cents=800,
        grace_minutes=15,
        max_stay_minutes=720,
        ev_price_cents=45,
        idle_fee_cents_per_minute=10,
        idle_grace_minutes=15,
    )
    return conn


def enter(
    conn: sqlite3.Connection,
    code: str = "s1",
    plate: str = "AB12CDE",
    *,
    entered: str = "2026-03-10T18:00",
    **overrides: object,
) -> dict:
    values: dict[str, object] = {
        "code": code,
        "lot_code": "MAIN",
        "plate": plate,
        "entered_at": entered,
    }
    values.update(overrides)
    return parking.enter_session(conn, ACTOR, **values)  # type: ignore[arg-type]


def permit(
    conn: sqlite3.Connection,
    code: str = "p1",
    plate: str = "AB12CDE",
    kind: str = "staff",
    **overrides: object,
) -> dict:
    values: dict[str, object] = {
        "code": code,
        "lot_code": "MAIN",
        "plate": plate,
        "holder_name": "Pat Holder",
        "kind": kind,
        "valid_from_on": "2026-01-01",
        "valid_until_on": "2026-12-31",
    }
    values.update(overrides)
    return parking.create_permit(conn, ACTOR, **values)  # type: ignore[arg-type]


# ------------------------------------------------------------------- tariffs


def test_charge_arithmetic(house: sqlite3.Connection) -> None:
    lot = parking.get_lot(house, "MAIN")
    entered = datetime(2026, 3, 10, 18, 0)
    grace = parking.compute_charge(lot, entered, datetime(2026, 3, 10, 18, 15))
    assert grace["charge_cents"] == 0
    assert grace["tariff_kind"] == "grace"
    # 2h20m rounds up to three hours at $2.50.
    hourly = parking.compute_charge(lot, entered, datetime(2026, 3, 10, 20, 20))
    assert hourly["minutes"] == 140
    assert hourly["charge_cents"] == 750
    assert hourly["tariff_kind"] == "hourly"
    # Eight hours would be $20 hourly; the daily cap holds it to $15.
    capped = parking.compute_charge(lot, entered, datetime(2026, 3, 11, 2, 0))
    assert capped["charge_cents"] == 1500
    assert capped["tariff_kind"] == "daily_cap"
    # Thirty hours: one capped day plus six hours capped again.
    long_stay = parking.compute_charge(lot, entered, datetime(2026, 3, 12, 0, 0))
    assert long_stay["charge_cents"] == 3000
    assert long_stay["overstay"] is True
    # Event flat replaces hourly for twelve hours, then hourly resumes.
    event = parking.compute_charge(lot, entered, datetime(2026, 3, 10, 23, 0), event=True)
    assert event["charge_cents"] == 800
    assert event["tariff_kind"] == "event"
    event_long = parking.compute_charge(lot, entered, datetime(2026, 3, 11, 8, 0), event=True)
    assert event_long["charge_cents"] == 800 + 2 * 250
    # A 50% permit halves the charge; a full permit zeroes it.
    half = parking.compute_charge(lot, entered, datetime(2026, 3, 10, 20, 0), discount_bp=5000)
    assert half["gross_cents"] == 500
    assert half["discount_cents"] == 250
    assert half["charge_cents"] == 250
    free = parking.compute_charge(lot, entered, datetime(2026, 3, 10, 20, 0), discount_bp=10_000)
    assert free["charge_cents"] == 0
    assert free["tariff_kind"] == "permit"
    with pytest.raises(ValidationError, match="after entered_at"):
        parking.compute_charge(lot, entered, entered)


def test_lot_validation(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError, match="already exists"):
        parking.create_lot(
            house,
            ACTOR,
            code="main",
            venue_code="GRAND",
            name="Again",
            capacities={"standard": 1},
            hourly_cents=100,
        )
    with pytest.raises(ValidationError, match="at least one bay"):
        parking.create_lot(
            house,
            ACTOR,
            code="empty",
            venue_code="GRAND",
            name="Empty",
            capacities={},
            hourly_cents=100,
        )
    with pytest.raises(ValidationError, match="per-kWh price"):
        parking.create_lot(
            house,
            ACTOR,
            code="evlot",
            venue_code="GRAND",
            name="EV",
            capacities={"ev": 2},
            hourly_cents=100,
        )
    with pytest.raises(NotFoundError):
        parking.get_lot(house, "NOPE")
    lot = parking.get_lot(house, "MAIN")
    assert lot["total_capacity"] == 8
    assert lot["capacities"]["accessible"] == 1
    assert lot["occupancy"]["standard"]["free"] == 3
    assert len(parking.list_lots(house, venue_code="GRAND")) == 1


# ------------------------------------------------------------------- permits


def test_permit_rules(house: sqlite3.Connection) -> None:
    made = permit(house)
    assert made["discount_bp"] == 10_000
    assert made["entitled_bays"] == ["staff", "standard", "ev"]
    # One live permit per plate, even at another validity overlap.
    with pytest.raises(ConflictError, match="already holds permit"):
        permit(house, code="p2", kind="visitor")
    visitor = permit(
        house,
        code="p2",
        plate="XY99ZZZ",
        kind="visitor",
        price_cents=5000,
        valid_until_on="2026-06-30",
    )
    assert visitor["discount_bp"] == 5000
    assert visitor["price_cents"] == 5000
    with pytest.raises(ValidationError, match="at most a year"):
        permit(
            house,
            code="p3",
            plate="LONG1",
            valid_from_on="2026-01-01",
            valid_until_on="2027-06-01",
        )
    with pytest.raises(ValidationError, match="plate must be"):
        permit(house, code="p3", plate="!")
    renewed = parking.renew_permit(house, ACTOR, "P2", new_valid_until_on="2026-12-31")
    assert renewed["valid_until_on"] == "2026-12-31"
    parking.set_permit_status(house, ACTOR, "P2", "suspended", reason="Unpaid")
    with pytest.raises(StateError, match="suspended"):
        parking.renew_permit(house, ACTOR, "P2", new_valid_until_on="2027-01-01")
    parking.set_permit_status(house, ACTOR, "P2", "active")
    with pytest.raises(ValidationError, match="needs a reason"):
        parking.set_permit_status(house, ACTOR, "P2", "revoked")
    revoked = parking.set_permit_status(
        house, ACTOR, "P2", "revoked", reason="Fraudulent application"
    )
    assert revoked["status"] == "revoked"
    # The plate is free to hold a new permit after revocation.
    again = permit(house, code="p4", plate="XY99ZZZ", kind="visitor")
    assert again["status"] == "active"
    assert len(parking.list_permits(house, kind="visitor")) == 2
    view = parking.get_permit(house, "P1", as_of="2026-03-10")
    assert view["valid_on_as_of"] is True
    assert view["days_left"] == 296


# ------------------------------------------------------------------ sessions


def test_session_lifecycle_and_payment(house: sqlite3.Connection) -> None:
    session = enter(house)
    assert session["status"] == "open"
    assert session["permit_code"] is None
    with pytest.raises(ConflictError, match="already inside"):
        enter(house, code="s2")
    quote = parking.get_session(house, "S1", as_of="2026-03-10T20:00")
    assert quote["minutes_so_far"] == 120
    assert quote["charge_so_far_cents"] == 500
    closed = parking.exit_session(house, ACTOR, "S1", exited_at="2026-03-10T20:20")
    assert closed["minutes"] == 140
    assert closed["charge_cents"] == 750
    assert closed["payment_status"] == "unpaid"
    with pytest.raises(ConflictError, match="owes 750"):
        parking.pay_session(
            house, ACTOR, "S1", amount_cents=700, reference="CARD-1", on="2026-03-10"
        )
    paid = parking.pay_session(
        house, ACTOR, "S1", amount_cents=750, reference="CARD-1", on="2026-03-10"
    )
    assert paid["payment_status"] == "paid"
    assert paid["paid_cents"] == 750
    with pytest.raises(StateError, match="already paid"):
        parking.pay_session(
            house, ACTOR, "S1", amount_cents=750, reference="CARD-2", on="2026-03-10"
        )
    # Grace stays close free and already settled.
    enter(house, code="s2", plate="GRACE1", entered="2026-03-10T21:00")
    free = parking.exit_session(house, ACTOR, "S2", exited_at="2026-03-10T21:10")
    assert free["charge_cents"] == 0
    assert free["tariff_kind"] == "grace"
    assert free["payment_status"] == "paid"
    # Waiving an unpaid charge records the reason.
    enter(house, code="s3", plate="WAIVE1", entered="2026-03-10T18:00")
    parking.exit_session(house, ACTOR, "S3", exited_at="2026-03-10T19:00")
    waived = parking.waive_session(house, ACTOR, "S3", reason="Barrier fault")
    assert waived["payment_status"] == "waived"
    assert len(parking.list_sessions(house, status="closed")) == 3


def test_capacity_and_bay_entitlement(house: sqlite3.Connection) -> None:
    # Accessible and staff bays refuse cars without entitled permits.
    with pytest.raises(ConflictError, match="accessible permit"):
        enter(house, bay_type="accessible")
    with pytest.raises(ConflictError, match="staff or artist permit"):
        enter(house, bay_type="staff")
    permit(house, code="acc1", plate="ACC111", kind="accessible")
    session = enter(house, code="s-acc", plate="acc-111", bay_type="accessible")
    assert session["permit_code"] == "ACC1"
    assert session["discount_bp"] == 10_000
    # The single accessible bay is now full.
    permit(house, code="acc2", plate="ACC222", kind="accessible")
    with pytest.raises(ConflictError, match="are occupied"):
        enter(house, code="s-acc2", plate="ACC222", bay_type="accessible")
    # A visitor permit does not entitle its holder to a staff bay.
    permit(house, code="vis1", plate="VIS111", kind="visitor")
    with pytest.raises(ConflictError, match="staff or artist permit"):
        enter(house, code="s-vis", plate="VIS111", bay_type="staff")
    # Staff permit holder parks free in the staff bay.
    permit(house)
    staff = enter(house, code="s-staff", bay_type="staff")
    assert staff["permit_code"] == "P1"
    closed = parking.exit_session(house, ACTOR, "S-STAFF", exited_at="2026-03-10T23:00")
    assert closed["gross_cents"] == 1250
    assert closed["charge_cents"] == 0
    assert closed["tariff_kind"] == "permit"
    # Standard capacity is three; the fourth car is refused.
    for index in range(3):
        enter(house, code=f"std{index}", plate=f"STD{index}11")
    with pytest.raises(ConflictError, match="are occupied"):
        enter(house, code="std3", plate="STD311")
    # Capacity cannot shrink below the cars inside.
    with pytest.raises(ConflictError, match="cannot fall"):
        parking.set_capacity(house, ACTOR, "MAIN", "standard", 2)
    grown = parking.set_capacity(house, ACTOR, "MAIN", "standard", 10)
    assert grown["capacities"]["standard"] == 10
    enter(house, code="std3", plate="STD311")
    occupancy = parking.occupancy_report(house, "MAIN")
    standard = next(r for r in occupancy["by_bay_type"] if r["bay_type"] == "standard")
    assert standard["open"] == 4
    assert standard["occupancy_bp"] == 4000
    # Closing needs an empty car park.
    with pytest.raises(StateError, match="still open"):
        parking.set_lot_status(house, ACTOR, "MAIN", "closed")


def test_event_rate_and_overstay(house: sqlite3.Connection) -> None:
    enter(house, event=True, event_name="Opening night")
    closed = parking.exit_session(house, ACTOR, "S1", exited_at="2026-03-10T23:30")
    assert closed["tariff_kind"] == "event"
    assert closed["charge_cents"] == 800
    # Thirteen hours exceeds the twelve-hour maximum stay.
    enter(house, code="s2", plate="LONG11", entered="2026-03-10T08:00")
    overstay = parking.exit_session(house, ACTOR, "S2", exited_at="2026-03-10T21:00")
    assert overstay["overstay"] is True
    assert overstay["charge_cents"] == 1500


# ------------------------------------------------------------------------ EV


def test_ev_charging_and_idle_fees(house: sqlite3.Connection) -> None:
    enter(house, bay_type="ev")
    charge = parking.start_ev_charge(
        house, ACTOR, code="ev1", session_code="S1", started_at="2026-03-10T18:05"
    )
    assert charge["price_per_kwh_cents"] == 45
    with pytest.raises(ConflictError, match="already live"):
        parking.start_ev_charge(
            house, ACTOR, code="ev2", session_code="S1", started_at="2026-03-10T18:10"
        )
    # The car cannot leave mid-charge.
    with pytest.raises(StateError, match="unfinished"):
        parking.exit_session(house, ACTOR, "S1", exited_at="2026-03-10T20:00")
    completed = parking.complete_ev_charge(
        house,
        ACTOR,
        "EV1",
        kwh_milli=parking.parse_kwh_milli("20.5"),
        completed_at="2026-03-10T19:05",
    )
    # 20.5 kWh at 45 cents is 922.5 cents, rounded half up.
    assert completed["kwh"] == "20.5 kWh"
    assert completed["energy_cents"] == 923
    finished = parking.finish_ev_charge(house, ACTOR, "EV1", ended_at="2026-03-10T19:50")
    # 45 minutes after completion, 15 free, 30 idle at 10 cents.
    assert finished["idle_minutes"] == 30
    assert finished["idle_cents"] == 300
    assert finished["total_cents"] == 1223
    closed = parking.exit_session(house, ACTOR, "S1", exited_at="2026-03-10T20:00")
    assert closed["ev_total_cents"] == 1223
    assert closed["charge_cents"] == 500
    # Non-EV bays cannot charge.
    enter(house, code="s2", plate="STD111")
    with pytest.raises(ConflictError, match="not an EV bay"):
        parking.start_ev_charge(
            house, ACTOR, code="ev3", session_code="S2", started_at="2026-03-10T18:05"
        )
    assert parking.parse_kwh_milli("0.125") == 125
    with pytest.raises(ValidationError, match="kwh must be"):
        parking.parse_kwh_milli("1.2345")
    assert len(parking.list_ev_charges(house, status="finished")) == 1


# --------------------------------------------------------------- enforcement


def test_notice_lifecycle_early_payment(house: sqlite3.Connection) -> None:
    notice = parking.issue_notice(
        house,
        ACTOR,
        code="n1",
        lot_code="MAIN",
        plate="AB12CDE",
        kind="no_permit",
        issued_at="2026-03-10T19:00",
    )
    assert notice["fine_cents"] == 7000
    assert notice["early_payment_until"] == "2026-03-24"
    assert notice["appeal_until"] == "2026-04-07"
    view = parking.get_notice(house, "N1", as_of="2026-03-20")
    assert view["amount_due_cents"] == 3500
    view = parking.get_notice(house, "N1", as_of="2026-03-25")
    assert view["amount_due_cents"] == 7000
    with pytest.raises(ConflictError, match="owes 3500"):
        parking.pay_notice(
            house, ACTOR, "N1", amount_cents=7000, reference="PAY-1", on="2026-03-20"
        )
    paid = parking.pay_notice(
        house, ACTOR, "N1", amount_cents=3500, reference="PAY-1", on="2026-03-20"
    )
    assert paid["status"] == "paid"
    assert paid["paid_cents"] == 3500


def test_notice_appeal_and_escalation(house: sqlite3.Connection) -> None:
    parking.issue_notice(
        house,
        ACTOR,
        code="n1",
        lot_code="MAIN",
        plate="ACC999",
        kind="accessible_misuse",
        issued_at="2026-03-10T19:00",
    )
    appealed = parking.appeal_notice(
        house, ACTOR, "N1", on="2026-03-15", grounds="Badge was displayed"
    )
    assert appealed["status"] == "appealed"
    with pytest.raises(StateError, match="under appeal"):
        parking.pay_notice(
            house, ACTOR, "N1", amount_cents=7500, reference="PAY-1", on="2026-03-16"
        )
    upheld = parking.decide_appeal(
        house, ACTOR, "N1", "upheld", on="2026-03-20", reason="No badge in photos"
    )
    assert upheld["status"] == "upheld"
    # The early discount is gone once an appeal is upheld.
    assert parking.get_notice(house, "N1", as_of="2026-03-21")["amount_due_cents"] == 15000
    with pytest.raises(ConflictError, match="cannot escalate"):
        parking.escalate_notice(house, ACTOR, "N1", on="2026-04-17")
    escalated = parking.escalate_notice(house, ACTOR, "N1", on="2026-04-18")
    assert escalated["status"] == "escalated"
    assert escalated["amount_due_cents"] == 30000
    paid = parking.pay_notice(
        house, ACTOR, "N1", amount_cents=30000, reference="PAY-2", on="2026-04-20"
    )
    assert paid["paid_cents"] == 30000
    # A late appeal is refused; cancellation needs a reason trail.
    parking.issue_notice(
        house,
        ACTOR,
        code="n2",
        lot_code="MAIN",
        plate="LATE11",
        kind="overstay",
        issued_at="2026-03-10T19:00",
    )
    with pytest.raises(ConflictError, match="appeal window"):
        parking.appeal_notice(house, ACTOR, "N2", on="2026-04-08", grounds="Too late")
    cancelled = parking.cancel_notice(house, ACTOR, "N2", on="2026-04-09", reason="Issued in error")
    assert cancelled["status"] == "cancelled"
    assert parking.get_notice(house, "N2", as_of="2026-04-10")["amount_due_cents"] == 0


def test_overstay_notice_must_be_earned(house: sqlite3.Connection) -> None:
    enter(house, entered="2026-03-10T08:00")
    with pytest.raises(ConflictError, match="has not overstayed"):
        parking.issue_notice(
            house,
            ACTOR,
            code="n1",
            lot_code="MAIN",
            plate="AB12CDE",
            kind="overstay",
            issued_at="2026-03-10T12:00",
            session_code="S1",
        )
    notice = parking.issue_notice(
        house,
        ACTOR,
        code="n1",
        lot_code="MAIN",
        plate="AB12CDE",
        kind="overstay",
        issued_at="2026-03-10T21:00",
        session_code="S1",
    )
    assert notice["fine_cents"] == 5000
    with pytest.raises(ConflictError, match="already covers"):
        parking.issue_notice(
            house,
            ACTOR,
            code="n2",
            lot_code="MAIN",
            plate="AB12CDE",
            kind="overstay",
            issued_at="2026-03-10T22:00",
            session_code="S1",
        )


# ------------------------------------------------------------------- reports


def test_reports_and_digest(house: sqlite3.Connection) -> None:
    permit(
        house,
        code="vis1",
        plate="VIS111",
        kind="visitor",
        price_cents=5000,
        valid_from_on="2026-03-01",
    )
    enter(house, plate="VIS111", entered="2026-03-10T18:00")
    closed = parking.exit_session(house, ACTOR, "S1", exited_at="2026-03-10T20:00")
    # Visitor permit halves the $5 hourly charge.
    assert closed["charge_cents"] == 250
    enter(house, code="s2", plate="EV1111", bay_type="ev", entered="2026-03-10T18:00")
    parking.start_ev_charge(
        house, ACTOR, code="ev1", session_code="S2", started_at="2026-03-10T18:05"
    )
    parking.complete_ev_charge(
        house, ACTOR, "EV1", kwh_milli=10_000, completed_at="2026-03-10T19:00"
    )
    parking.finish_ev_charge(house, ACTOR, "EV1", ended_at="2026-03-10T19:10")
    parking.exit_session(house, ACTOR, "S2", exited_at="2026-03-10T19:30")
    parking.issue_notice(
        house,
        ACTOR,
        code="n1",
        lot_code="MAIN",
        plate="BAD111",
        kind="no_permit",
        issued_at="2026-03-10T19:00",
    )
    parking.pay_notice(house, ACTOR, "N1", amount_cents=3500, reference="PAY-1", on="2026-03-10")
    revenue = parking.revenue_report(house, from_on="2026-03-01", to_on="2026-03-10")
    assert revenue["by_tariff"]["hourly"]["sessions"] == 2
    assert revenue["session_charge_cents"] == 250 + 500
    assert revenue["by_permit_kind"]["visitor"]["charge_cents"] == 250
    assert revenue["notice_cents"] == 3500
    assert revenue["ev_energy_cents"] == 450
    assert revenue["ev_idle_cents"] == 0
    assert revenue["permit_cents"] == 5000
    assert revenue["total_cents"] == 750 + 3500 + 450 + 5000
    assert revenue["unpaid_sessions"] == 2
    assert revenue["unpaid_cents"] == 750

    parking.issue_notice(
        house,
        ACTOR,
        code="n2",
        lot_code="MAIN",
        plate="OLD111",
        kind="overstay",
        issued_at="2026-02-01T19:00",
    )
    enforcement = parking.enforcement_report(house, as_of="2026-03-10")
    assert enforcement["by_status"] == {"paid": 1, "issued": 1}
    assert enforcement["live_notices"] == 1
    assert enforcement["outstanding_cents"] == 5000
    assert enforcement["appeal_overdue_count"] == 1
    assert enforcement["paid_cents"] == 3500

    enter(house, code="s3", plate="STAY11", entered="2026-03-10T06:00")
    digest = parking.digest(house, at="2026-03-10T20:00")
    assert digest["open_sessions"] == 1
    assert digest["overstay_count"] == 1
    assert digest["overstays_now"][0]["plate"] == "STAY11"
    # One overstay plus one notice past its appeal deadline.
    assert digest["attention_count"] == 2


# --------------------------------------------------------- migration/export


def test_migration_from_schema_71_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 72
    assert [number for number, _ in MIGRATIONS] == sorted(number for number, _ in MIGRATIONS)
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    raw.row_factory = sqlite3.Row
    for number, script in MIGRATIONS:
        if number > 71:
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
        assert current_version(conn) == SCHEMA_VERSION
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "parking_lots",
            "parking_capacities",
            "parking_permits",
            "parking_sessions",
            "parking_notices",
            "ev_charging",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()
    from cuelight import portability

    enter(house)
    target = tmp_path / "export.json"
    result = portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert result["counts"]["parking_lots"] == 1
    assert result["counts"]["parking_sessions"] == 1
    assert {row["bay_type"] for row in payload["tables"]["parking_capacities"]} == {
        "standard",
        "accessible",
        "ev",
        "coach",
        "staff",
    }


# --------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    capsys.readouterr()
    assert (
        run(
            "parking",
            "lot-add",
            "main",
            "GRAND",
            "Main car park",
            "2.50",
            "--standard",
            "3",
            "--accessible",
            "1",
            "--ev",
            "2",
            "--staff",
            "1",
            "--daily-cap",
            "15",
            "--event-flat",
            "8",
            "--max-stay-minutes",
            "720",
            "--ev-price",
            "0.45",
            "--idle-fee-per-minute",
            "0.10",
        )
        == 0
    )
    assert "7 bay(s)" in capsys.readouterr().out
    assert run("parking", "enter", "s1", "MAIN", "AB12CDE", "2026-03-10T18:00") == 0
    assert "standard bay" in capsys.readouterr().out
    assert run("parking", "exit", "S1", "2026-03-10T20:20") == 0
    assert "$7.50 (hourly)" in capsys.readouterr().out
    assert run("parking", "session-pay", "S1", "7.50", "CARD-1", "2026-03-10") == 0
    assert "paid $7.50" in capsys.readouterr().out
    assert (
        run(
            "parking",
            "permit-add",
            "acc1",
            "MAIN",
            "ACC111",
            "Ann Access",
            "accessible",
            "2026-01-01",
            "2026-12-31",
        )
        == 0
    )
    assert "discount 100.00%" in capsys.readouterr().out
    assert (
        run(
            "parking",
            "enter",
            "s2",
            "MAIN",
            "ACC111",
            "2026-03-10T18:00",
            "--bay-type",
            "accessible",
        )
        == 0
    )
    assert "on permit ACC1" in capsys.readouterr().out
    assert run("parking", "occupancy", "MAIN") == 0
    assert "1 of 7 bay(s) occupied" in capsys.readouterr().out
    assert (
        run(
            "parking",
            "notice-issue",
            "n1",
            "MAIN",
            "BAD111",
            "no_permit",
            "2026-03-10T19:00",
        )
        == 0
    )
    assert "fine $70.00" in capsys.readouterr().out
    assert run("parking", "notice-pay", "N1", "35", "PAY-1", "2026-03-12") == 0
    assert "paid $35.00" in capsys.readouterr().out
    assert run("parking", "revenue", "2026-03-10", "2026-03-12") == 0
    assert "total $42.50" in capsys.readouterr().out
    assert run("--json", "parking", "lot-show", "MAIN") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "MAIN"
    assert payload["capacities"]["ev"] == 2
    assert run("parking", "digest", "2026-03-10T20:00") == 0
    assert "1 session(s) open" in capsys.readouterr().out
    # Accessible bays without a permit are a negative answer (exit 1).
    assert (
        run(
            "parking",
            "enter",
            "s3",
            "MAIN",
            "NOPE11",
            "2026-03-10T18:00",
            "--bay-type",
            "accessible",
        )
        == 1
    )
    capsys.readouterr()
    # Mutations without an actor are unusable input (exit 2).
    assert run("parking", "enter", "s4", "MAIN", "AB12CDE", "2026-03-10T18:00", actor=None) == 2
    capsys.readouterr()
    assert run("parking", "lot-show", "NOPE") == 1
    capsys.readouterr()
