"""Digital capture: consents gate release, windows, sales splits."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import capture, people
from cuelight.errors import ConflictError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    people.add_person(conn, ACTOR, code="ana", name="Ana Actor", email="ana@example.org")
    people.add_person(conn, ACTOR, code="ben", name="Ben Bard", email="ben@example.org")
    capture.add_capture(
        conn,
        ACTOR,
        code="hamlet-film",
        production_code="HAMLET",
        rights_from="2026-10-01",
        rights_to="2027-09-30",
        capture_cost_cents=500_000,
    )
    capture.add_consent(conn, ACTOR, "HAMLET-FILM", "ANA", kind="cast", fee_cents=25_000)
    capture.add_consent(conn, ACTOR, "HAMLET-FILM", "BEN", kind="creative", fee_cents=10_000)
    return conn


def ready(conn: sqlite3.Connection, grant: bool = True) -> None:
    if grant:
        capture.set_consent_status(
            conn, ACTOR, "HAMLET-FILM", "ANA", "granted", decided_on="2026-09-20"
        )
        capture.set_consent_status(
            conn, ACTOR, "HAMLET-FILM", "BEN", "granted", decided_on="2026-09-21"
        )
    capture.set_capture_status(conn, ACTOR, "HAMLET-FILM", "captured", capture_on="2026-10-01")
    capture.set_capture_status(conn, ACTOR, "HAMLET-FILM", "editing")
    capture.set_capture_status(conn, ACTOR, "HAMLET-FILM", "ready")


def live_release(conn: sqlite3.Connection) -> int:
    release = capture.add_release(
        conn,
        ACTOR,
        "HAMLET-FILM",
        platform="StageStream",
        window_from="2026-11-01",
        window_to="2026-11-30",
        price_cents=1_500,
        house_share_bp=7000,
    )
    capture.set_release_status(conn, ACTOR, int(release["id"]), "live")
    return int(release["id"])


def test_consent_gate_blocks_release(house: sqlite3.Connection) -> None:
    conn = house
    capture.set_consent_status(conn, ACTOR, "HAMLET-FILM", "ANA", "granted")
    ready(conn, grant=False)
    with pytest.raises(StateError):  # BEN still pending
        capture.set_capture_status(conn, ACTOR, "HAMLET-FILM", "released")
    with pytest.raises(StateError):  # and no platform window either
        capture.add_release(
            conn,
            ACTOR,
            "HAMLET-FILM",
            platform="StageStream",
            window_from="2026-11-01",
            window_to="2026-11-30",
        )
    gaps = capture.consent_gap_report(conn)
    assert gaps["blocked_captures"] == 1
    assert gaps["captures"][0]["blocking"][0]["person_code"] == "BEN"
    capture.set_consent_status(conn, ACTOR, "HAMLET-FILM", "BEN", "refused")
    with pytest.raises(StateError):
        capture.set_capture_status(conn, ACTOR, "HAMLET-FILM", "released")
    capture.set_consent_status(conn, ACTOR, "HAMLET-FILM", "BEN", "granted")
    released = capture.set_capture_status(conn, ACTOR, "HAMLET-FILM", "released")
    assert released["consent_fees_cents"] == 35_000
    fees = capture.fees_due_report(conn)
    assert fees["total_cents"] == 35_000
    assert fees["by_person"] == {"ANA": 25_000, "BEN": 10_000}
    with pytest.raises(StateError):  # cannot un-grant after release
        capture.set_consent_status(conn, ACTOR, "HAMLET-FILM", "ANA", "refused")


def test_release_window_rules(house: sqlite3.Connection) -> None:
    conn = house
    ready(conn)
    with pytest.raises(ValidationError):  # outside rights window
        capture.add_release(
            conn,
            ACTOR,
            "HAMLET-FILM",
            platform="StageStream",
            window_from="2027-09-01",
            window_to="2027-10-31",
        )
    release_id = live_release(conn)
    with pytest.raises(ConflictError):  # same platform overlap
        capture.add_release(
            conn,
            ACTOR,
            "HAMLET-FILM",
            platform="stagestream",
            window_from="2026-11-15",
            window_to="2026-12-15",
        )
    other = capture.add_release(  # different platform may overlap
        conn,
        ACTOR,
        "HAMLET-FILM",
        platform="EduPlay",
        window_from="2026-11-15",
        window_to="2026-12-15",
    )
    assert other["status"] == "scheduled"
    assert capture.get_release(conn, release_id)["platform"] == "StageStream"


def test_sales_split_and_guards(house: sqlite3.Connection) -> None:
    conn = house
    ready(conn)
    capture.set_capture_status(conn, ACTOR, "HAMLET-FILM", "released")
    release_id = live_release(conn)
    sale = capture.record_sales(
        conn,
        ACTOR,
        release_id,
        occurred_on="2026-11-02",
        views=100,
        gross_cents=150_000,
        refunds_cents=3_000,
        platform_fee_cents=7_000,
    )
    assert sale["net_cents"] == 140_000
    assert sale["house_cents"] == 98_000
    assert sale["platform_cents"] == 42_000
    with pytest.raises(ValidationError):  # outside window
        capture.record_sales(conn, ACTOR, release_id, occurred_on="2026-12-01", gross_cents=100)
    with pytest.raises(ValidationError):  # refunds over cumulative gross
        capture.record_sales(
            conn, ACTOR, release_id, occurred_on="2026-11-03", refunds_cents=200_000
        )
    with pytest.raises(ValidationError):  # fee over day's net
        capture.record_sales(
            conn,
            ACTOR,
            release_id,
            occurred_on="2026-11-03",
            gross_cents=1_000,
            platform_fee_cents=1_001,
        )
    view = capture.get_capture(conn, "HAMLET-FILM")
    assert view["views"] == 100
    assert view["net_cents"] == 140_000
    money = capture.money_report(conn, since="2026-11-01", until="2026-11-30")
    assert money["house_cents"] == 98_000
    assert money["by_platform"]["StageStream"]["views"] == 100


def test_withdrawal_takes_down_releases(house: sqlite3.Connection) -> None:
    conn = house
    ready(conn)
    capture.set_capture_status(conn, ACTOR, "HAMLET-FILM", "released")
    release_id = live_release(conn)
    capture.record_sales(
        conn, ACTOR, release_id, occurred_on="2026-11-02", views=10, gross_cents=15_000
    )
    capture.set_capture_status(conn, ACTOR, "HAMLET-FILM", "withdrawn")
    assert capture.get_release(conn, release_id)["status"] == "takedown"
    with pytest.raises(StateError):  # no sales after takedown
        capture.record_sales(conn, ACTOR, release_id, occurred_on="2026-11-03", gross_cents=100)


def test_lifecycle_and_rights_report(house: sqlite3.Connection) -> None:
    conn = house
    with pytest.raises(StateError):  # cannot skip stages
        capture.set_capture_status(conn, ACTOR, "HAMLET-FILM", "ready")
    with pytest.raises(ValidationError):  # captured needs a date
        capture.set_capture_status(conn, ACTOR, "HAMLET-FILM", "captured")
    rights = capture.rights_report(conn, as_of="2027-08-01", within_days=90)
    assert len(rights["rights_expiring"]) == 1
    rights = capture.rights_report(conn, as_of="2026-10-01", within_days=30)
    assert rights["rights_expiring"] == []


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("person", "add", "ANA", "Ana Actor", "ana@example.org") == 0
    assert run("capture", "add", "HAMLET-FILM", "HAMLET", "2026-10-01", "2027-09-30") == 0
    assert run("capture", "consent-add", "HAMLET-FILM", "ANA", "--fee", "250.00") == 0
    assert run("capture", "consent-status", "HAMLET-FILM", "ANA", "granted") == 0
    assert run("capture", "status", "HAMLET-FILM", "captured", "--capture-on", "2026-10-01") == 0
    assert run("capture", "status", "HAMLET-FILM", "editing") == 0
    assert run("capture", "status", "HAMLET-FILM", "ready") == 0
    assert run("capture", "status", "HAMLET-FILM", "released") == 0
    assert (
        run(
            "capture",
            "release-add",
            "HAMLET-FILM",
            "StageStream",
            "2026-11-01",
            "2026-11-30",
            "--price",
            "15.00",
        )
        == 0
    )
    assert run("capture", "release-status", "1", "live") == 0
    assert (
        run(
            "capture",
            "sales",
            "1",
            "2026-11-02",
            "--views",
            "100",
            "--gross",
            "1500.00",
            "--platform-fee",
            "70.00",
        )
        == 0
    )
    assert run("capture", "report", "money", "--since", "2026-11-01", "--until", "2026-11-30") == 0
    assert run("capture", "report", "fees") == 0
    out = capsys.readouterr().out
    assert "HAMLET-FILM" in out
