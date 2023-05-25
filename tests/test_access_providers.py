"""Access providers: booking clashes, lead time, fees, coverage targets."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import access
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house

CURTAIN = "2026-10-01T19:30"
BOOKED = "2026-09-01T10:00"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    access.add_provider(
        conn,
        ACTOR,
        code="captionco",
        name="CaptionCo",
        email="bookings@captionco.example",
        kinds=("captioned",),
        prep_minutes=90,
        turnaround_minutes=30,
        min_lead_days=7,
    )
    access.add_provider(
        conn,
        ACTOR,
        code="bsl-duo",
        name="BSL Duo",
        email="hello@bslduo.example",
        kinds=("sign_language", "audio_described"),
        prep_minutes=60,
        turnaround_minutes=45,
        min_lead_days=14,
    )
    return conn


def provision(conn: sqlite3.Connection, performance_id: int, kind: str = "captioned") -> dict:
    return access.add_provision(
        conn,
        ACTOR,
        performance_id=performance_id,
        kind=kind,
        capacity=10,
        provider_name="TBC",
    )


def test_provider_registration_rules(house: sqlite3.Connection) -> None:
    provider = access.get_provider(house, "CAPTIONCO")
    assert provider["kinds"] == ["captioned"]
    assert provider["prep_minutes"] == 90
    with pytest.raises(ConflictError):
        access.add_provider(
            house,
            ACTOR,
            code="captionco",
            name="Again",
            email="a@b.example",
            kinds=("captioned",),
        )
    with pytest.raises(ValidationError):  # no kinds
        access.add_provider(house, ACTOR, code="none", name="None", email="n@b.example", kinds=())
    with pytest.raises(ValidationError):  # unknown kind
        access.add_provider(
            house, ACTOR, code="odd", name="Odd", email="o@b.example", kinds=("telepathy",)
        )
    listed = access.list_providers(house, kind="audio_described")
    assert [p["code"] for p in listed] == ["BSL-DUO"]


def test_booking_skill_lead_and_clash(house: sqlite3.Connection) -> None:
    perf1 = add_performance(house, CURTAIN)
    perf2 = add_performance(house, "2026-10-01T14:30")  # matinee same day
    captioned = provision(house, perf1)
    with pytest.raises(ValidationError) as exc:  # BSL Duo does not caption
        access.book_provider(
            house,
            ACTOR,
            provision_id=int(captioned["id"]),
            provider_code="BSL-DUO",
            fee_cents=30_000,
            booked_at=BOOKED,
        )
    assert exc.value.code == "kind_not_covered"
    with pytest.raises(ConflictError) as exc:  # inside the 7-day lead
        access.book_provider(
            house,
            ACTOR,
            provision_id=int(captioned["id"]),
            provider_code="CAPTIONCO",
            fee_cents=30_000,
            booked_at="2026-09-28T10:00",
        )
    assert exc.value.code == "lead_time"
    booking = access.book_provider(
        house,
        ACTOR,
        provision_id=int(captioned["id"]),
        provider_code="CAPTIONCO",
        fee_cents=30_000,
        booked_at=BOOKED,
    )
    assert booking["status"] == "requested"
    assert booking["owed_cents"] == 30_000
    with pytest.raises(ConflictError) as exc:  # same provider, same provision
        access.book_provider(
            house,
            ACTOR,
            provision_id=int(captioned["id"]),
            provider_code="CAPTIONCO",
            fee_cents=30_000,
            booked_at=BOOKED,
        )
    assert exc.value.code == "booking_exists"
    # Matinee ends 14:30 + 140m runtime = 16:50, +30m turnaround = 17:20.
    # Evening service starts 19:30, prep 90m -> committed from 18:00: fits.
    matinee = provision(house, perf2)
    second = access.book_provider(
        house,
        ACTOR,
        provision_id=int(matinee["id"]),
        provider_code="CAPTIONCO",
        fee_cents=25_000,
        booked_at=BOOKED,
    )
    assert second["status"] == "requested"


def test_booking_clash_with_prep(house: sqlite3.Connection) -> None:
    # Two productions would be needed for same-evening overlap on one
    # stage; instead overlap via a touch tour starting before curtain.
    perf1 = add_performance(house, CURTAIN)
    captioned = provision(house, perf1)
    access.book_provider(
        house,
        ACTOR,
        provision_id=int(captioned["id"]),
        provider_code="CAPTIONCO",
        fee_cents=30_000,
        booked_at=BOOKED,
    )
    access.add_provider(
        house,
        ACTOR,
        code="multi",
        name="Multi Access",
        email="m@multi.example",
        kinds=("captioned", "touch_tour"),
        prep_minutes=30,
        turnaround_minutes=30,
        min_lead_days=0,
    )
    tour = access.add_provision(
        house,
        ACTOR,
        performance_id=perf1,
        kind="touch_tour",
        capacity=12,
        start_offset_minutes=75,
    )
    access.book_provider(
        house,
        ACTOR,
        provision_id=int(tour["id"]),
        provider_code="MULTI",
        fee_cents=10_000,
        booked_at=BOOKED,
    )
    with pytest.raises(ConflictError) as exc:
        access.book_provider(
            house,
            ACTOR,
            provision_id=int(captioned["id"]),
            provider_code="MULTI",
            fee_cents=30_000,
            booked_at=BOOKED,
        )
    assert exc.value.code == "provider_clash"


def confirmed_booking(conn: sqlite3.Connection) -> tuple[int, int]:
    """Provision + provider booking, both confirmed. Returns ids."""
    perf = add_performance(conn, CURTAIN)
    captioned = provision(conn, perf)
    booking = access.book_provider(
        conn,
        ACTOR,
        provision_id=int(captioned["id"]),
        provider_code="CAPTIONCO",
        fee_cents=30_000,
        booked_at=BOOKED,
    )
    access.set_provision_status(conn, ACTOR, int(captioned["id"]), "confirmed")
    access.set_booking_status(conn, ACTOR, int(booking["id"]), "confirmed")
    return int(captioned["id"]), int(booking["id"])


def test_booking_lifecycle_invoice_and_payment(house: sqlite3.Connection) -> None:
    perf = add_performance(house, CURTAIN)
    captioned = provision(house, perf)
    booking = access.book_provider(
        house,
        ACTOR,
        provision_id=int(captioned["id"]),
        provider_code="CAPTIONCO",
        fee_cents=30_000,
        booked_at=BOOKED,
    )
    booking_id = int(booking["id"])
    with pytest.raises(StateError) as exc:  # provision not confirmed yet
        access.set_booking_status(house, ACTOR, booking_id, "confirmed")
    assert exc.value.code == "provision_not_confirmed"
    access.set_provision_status(house, ACTOR, int(captioned["id"]), "confirmed")
    access.set_booking_status(house, ACTOR, booking_id, "confirmed")
    with pytest.raises(StateError) as exc:  # provision not delivered yet
        access.set_booking_status(house, ACTOR, booking_id, "delivered")
    assert exc.value.code == "provision_not_delivered"
    with pytest.raises(StateError) as exc:  # cannot invoice before delivery
        access.invoice_booking(
            house, ACTOR, booking_id, invoiced_on="2026-10-02", reference="INV-1"
        )
    assert exc.value.code == "not_invoiceable"
    access.set_provision_status(house, ACTOR, int(captioned["id"]), "delivered")
    access.set_booking_status(house, ACTOR, booking_id, "delivered")
    with pytest.raises(StateError) as exc:  # pay only against an invoice
        access.pay_booking(house, ACTOR, booking_id, amount_cents=1, paid_on="2026-10-03")
    assert exc.value.code == "not_invoiced"
    invoiced = access.invoice_booking(
        house, ACTOR, booking_id, invoiced_on="2026-10-02", reference="INV-1"
    )
    assert invoiced["owed_cents"] == 30_000
    assert invoiced["balance_cents"] == 30_000
    with pytest.raises(StateError):  # invoiced once only
        access.invoice_booking(
            house, ACTOR, booking_id, invoiced_on="2026-10-03", reference="INV-2"
        )
    with pytest.raises(ConflictError) as exc:  # overpayment refused
        access.pay_booking(house, ACTOR, booking_id, amount_cents=30_001, paid_on="2026-10-03")
    assert exc.value.code == "overpayment"
    part = access.pay_booking(house, ACTOR, booking_id, amount_cents=12_500, paid_on="2026-10-03")
    assert part["balance_cents"] == 17_500
    done = access.pay_booking(house, ACTOR, booking_id, amount_cents=17_500, paid_on="2026-10-10")
    assert done["paid_cents"] == 30_000
    assert done["balance_cents"] == 0


def test_booking_cancellation_forfeits(house: sqlite3.Connection) -> None:
    fee = access.booking_cancellation_fee_cents
    assert fee(30_000, 3, confirmed=False) == 0  # requested cancels free
    assert fee(30_000, 14, confirmed=True) == 0
    assert fee(30_000, 13, confirmed=True) == 15_000
    assert fee(30_000, 7, confirmed=True) == 15_000
    assert fee(30_000, 6, confirmed=True) == 30_000

    _provision_id, booking_id = confirmed_booking(house)
    with pytest.raises(ValidationError) as exc:  # needs the date
        access.set_booking_status(house, ACTOR, booking_id, "cancelled")
    assert exc.value.code == "cancel_date_required"
    # Curtain 2022-10-01; cancelling 2022-09-25 is 6 days out: full fee.
    cancelled = access.set_booking_status(house, ACTOR, booking_id, "cancelled", on="2026-09-25")
    assert cancelled["cancellation_fee_cents"] == 30_000
    assert cancelled["owed_cents"] == 30_000
    access.invoice_booking(house, ACTOR, booking_id, invoiced_on="2026-09-26", reference="INV-C1")
    paid = access.pay_booking(house, ACTOR, booking_id, amount_cents=30_000, paid_on="2026-09-30")
    assert paid["balance_cents"] == 0


def test_provision_cancellation_cascades_to_bookings(house: sqlite3.Connection) -> None:
    provision_id, booking_id = confirmed_booking(house)
    access.set_provision_status(house, ACTOR, provision_id, "cancelled")
    booking = access.get_booking(house, booking_id)
    assert booking["status"] == "cancelled"
    assert booking["cancellation_fee_cents"] == 0  # house cancelled, no forfeit


def test_provider_deactivation_guard(house: sqlite3.Connection) -> None:
    _provision_id, booking_id = confirmed_booking(house)
    with pytest.raises(StateError) as exc:
        access.set_provider_status(house, ACTOR, "CAPTIONCO", "inactive")
    assert exc.value.code == "provider_has_bookings"
    access.set_booking_status(house, ACTOR, booking_id, "cancelled", on="2026-09-10")
    provider = access.set_provider_status(house, ACTOR, "CAPTIONCO", "inactive")
    assert provider["status"] == "inactive"
    perf = add_performance(house, "2026-10-08T19:30")
    captioned = provision(house, perf)
    with pytest.raises(StateError) as exc:  # inactive providers take no bookings
        access.book_provider(
            house,
            ACTOR,
            provision_id=int(captioned["id"]),
            provider_code="CAPTIONCO",
            fee_cents=30_000,
            booked_at=BOOKED,
        )
    assert exc.value.code == "provider_inactive"


def test_coverage_targets_and_gaps(house: sqlite3.Connection) -> None:
    perfs = [add_performance(house, f"2026-10-0{day}T19:30") for day in (1, 2, 3, 4)]
    provision(house, perfs[0])
    access.set_coverage_target(house, ACTOR, "HAMLET", "captioned", 5_000)
    access.set_coverage_target(house, ACTOR, "HAMLET", "sign_language", 2_500)
    gaps = access.coverage_gaps(house, "HAMLET")
    by_kind = {row["kind"]: row for row in gaps["kinds"]}
    # 4 performances, 50% target needs 2 captioned, have 1.
    assert by_kind["captioned"]["performances_needed"] == 2
    assert by_kind["captioned"]["shortfall"] == 1
    assert by_kind["sign_language"]["performances_needed"] == 1
    assert by_kind["sign_language"]["shortfall"] == 1
    assert by_kind["relaxed"]["target_bp"] is None
    assert by_kind["relaxed"]["shortfall"] is None
    # Retargeting replaces, and 25% of 4 needs exactly 1.
    access.set_coverage_target(house, ACTOR, "HAMLET", "captioned", 2_500)
    gaps = access.coverage_gaps(house, "HAMLET")
    captioned = {row["kind"]: row for row in gaps["kinds"]}["captioned"]
    assert captioned["shortfall"] == 0


def test_workload_and_production_costs(house: sqlite3.Connection) -> None:
    provision_id, booking_id = confirmed_booking(house)
    costs = access.production_costs(house, "HAMLET")
    assert costs["committed_cents"] == 30_000
    assert costs["owed_cents"] == 0  # not invoiced yet
    access.set_provision_status(house, ACTOR, provision_id, "delivered")
    access.set_booking_status(house, ACTOR, booking_id, "delivered")
    access.invoice_booking(house, ACTOR, booking_id, invoiced_on="2026-10-02", reference="INV-1")
    access.pay_booking(house, ACTOR, booking_id, amount_cents=10_000, paid_on="2026-10-03")
    costs = access.production_costs(house, "HAMLET")
    assert costs["by_kind"]["captioned"]["owed_cents"] == 30_000
    assert costs["paid_cents"] == 10_000
    assert costs["outstanding_cents"] == 20_000
    workload = access.provider_workload(house, provider_code="CAPTIONCO")
    assert workload[0]["bookings_by_status"]["delivered"] == 1
    assert workload[0]["fees_owed_cents"] == 30_000
    assert workload[0]["outstanding_cents"] == 20_000
    listed = access.list_bookings(house, status="delivered")
    assert [b["id"] for b in listed] == [booking_id]


def test_migration_from_schema_38(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 38:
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
        assert current_version(conn) == SCHEMA_VERSION >= 39
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "access_providers",
            "access_provider_kinds",
            "access_provider_bookings",
            "access_provider_payments",
            "access_coverage_targets",
        } <= tables
    finally:
        conn.close()


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "20") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", CURTAIN) == 0
    assert (
        run(
            "access",
            "provider-add",
            "CAPTIONCO",
            "CaptionCo",
            "bookings@captionco.example",
            "captioned",
            "--prep-minutes",
            "90",
            "--min-lead-days",
            "7",
        )
        == 0
    )
    assert run("access", "provider-list") == 0
    assert run("access", "provision-add", "1", "captioned", "10", "--provider", "CaptionCo") == 0
    assert run("access", "book", "1", "CAPTIONCO", "300.00", "--booked-at", BOOKED) == 0
    assert run("access", "provision-status", "1", "confirmed") == 0
    assert run("access", "booking-status", "1", "confirmed") == 0
    assert run("access", "bookings") == 0
    assert run("access", "provision-status", "1", "delivered") == 0
    assert run("access", "booking-status", "1", "delivered") == 0
    assert (
        run(
            "access",
            "booking-invoice",
            "1",
            "--on",
            "2026-10-02",
            "--reference",
            "INV-1",
        )
        == 0
    )
    assert run("access", "booking-pay", "1", "300.00", "--paid-on", "2026-10-03") == 0
    assert run("access", "target-set", "HAMLET", "captioned", "50") == 0
    assert run("access", "gaps", "HAMLET") == 0
    assert run("access", "workload") == 0
    assert run("access", "costs", "HAMLET") == 0
    assert run("access", "provider-status", "CAPTIONCO", "inactive") == 0
    capsys.readouterr()
