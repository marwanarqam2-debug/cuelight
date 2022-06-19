"""Accessibility: provisions, request capacity/waitlist, equipment pools."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import access, boxoffice, productions, venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house

CURTAIN = "2026-10-01T19:30"


def captioned(conn: sqlite3.Connection, performance_id: int, capacity: int = 4) -> dict:
    return access.add_provision(
        conn,
        ACTOR,
        performance_id=performance_id,
        kind="captioned",
        capacity=capacity,
        provider_name="CaptionCo",
        booking_deadline="2026-09-28T17:00",
    )


def request(conn: sqlite3.Connection, provision_id: int, name: str, seats: int = 1) -> dict:
    return access.add_request(
        conn, ACTOR, provision_id=provision_id, patron_name=name, seats_requested=seats
    )


def test_provision_rules(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    provision = captioned(conn, performance_id)
    assert provision["status"] == "planned"
    assert provision["seats_remaining"] == 4
    assert provision["venue_code"] == "GRAND"
    with pytest.raises(ConflictError):  # one live kind per performance
        captioned(conn, performance_id)
    with pytest.raises(ValidationError):  # captioning needs provider/equipment
        access.add_provision(
            conn,
            ACTOR,
            performance_id=performance_id,
            kind="audio_described",
            capacity=10,
        )
    described = access.add_provision(
        conn,
        ACTOR,
        performance_id=performance_id,
        kind="audio_described",
        capacity=10,
        equipment_note="House headset system, channel 2",
    )
    assert described["equipment_note"].startswith("House headset")
    with pytest.raises(ValidationError):  # touch tour must precede curtain
        access.add_provision(
            conn, ACTOR, performance_id=performance_id, kind="touch_tour", capacity=12
        )
    tour = access.add_provision(
        conn,
        ACTOR,
        performance_id=performance_id,
        kind="touch_tour",
        capacity=12,
        start_offset_minutes=75,
    )
    assert tour["starts_at"] == "2026-10-01T18:15"
    with pytest.raises(ValidationError):  # deadline after curtain
        access.add_provision(
            conn,
            ACTOR,
            performance_id=performance_id,
            kind="relaxed",
            capacity=50,
            booking_deadline="2026-10-01T19:30",
        )
    with pytest.raises(ValidationError):
        access.add_provision(conn, ACTOR, performance_id=performance_id, kind="relaxed", capacity=0)
    with pytest.raises(ValidationError):
        access.add_provision(
            conn, ACTOR, performance_id=performance_id, kind="subtitled", capacity=5
        )
    # Cancelling frees the kind for a fresh provision.
    access.set_provision_status(conn, ACTOR, int(tour["id"]), "cancelled")
    replacement = access.add_provision(
        conn,
        ACTOR,
        performance_id=performance_id,
        kind="touch_tour",
        capacity=8,
        start_offset_minutes=60,
    )
    assert replacement["capacity"] == 8
    assert len(access.list_provisions(conn, performance_id=performance_id)) == 4
    assert len(access.list_provisions(conn, kind="captioned", status="planned")) == 1
    with pytest.raises(NotFoundError):
        access.get_provision(conn, 999)


def test_provision_lifecycle_and_cascade(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    provision = captioned(conn, performance_id)
    pid = int(provision["id"])
    with pytest.raises(StateError):  # planned cannot jump to delivered
        access.set_provision_status(conn, ACTOR, pid, "delivered")
    patron = request(conn, pid, "Nadia")
    access.approve_request(conn, ACTOR, int(patron["id"]))
    access.set_pool(conn, ACTOR, venue_code="GRAND", kind="caption_unit", total_count=2)
    allocation = access.allocate_equipment(
        conn, ACTOR, provision_id=pid, equipment_kind="caption_unit", quantity=1
    )
    cancelled = access.set_provision_status(conn, ACTOR, pid, "cancelled")
    assert cancelled["status"] == "cancelled"
    assert access.get_request(conn, int(patron["id"]))["status"] == "cancelled"
    assert access.list_allocations(conn, provision_id=pid)[0]["status"] == "released"
    assert allocation["status"] == "allocated"  # snapshot from before
    with pytest.raises(StateError):  # terminal
        access.set_provision_status(conn, ACTOR, pid, "confirmed")
    with pytest.raises(StateError):  # no requests against a cancelled provision
        request(conn, pid, "Late")
    other = access.add_provision(
        conn, ACTOR, performance_id=performance_id, kind="hearing_loop", capacity=20
    )
    access.set_provision_status(conn, ACTOR, int(other["id"]), "confirmed")
    delivered = access.set_provision_status(conn, ACTOR, int(other["id"]), "delivered")
    assert delivered["status"] == "delivered"
    # A performed performance takes no new provisions.
    second = add_performance(conn, "2026-10-02T19:30")
    boxoffice.set_performance_status(conn, ACTOR, second, "on_sale")
    boxoffice.set_performance_status(conn, ACTOR, second, "performed", now="2026-10-03T00:00")
    with pytest.raises(StateError):
        access.add_provision(conn, ACTOR, performance_id=second, kind="relaxed", capacity=10)


def test_request_capacity_and_waitlist_promotion(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    provision = captioned(conn, performance_id, capacity=4)
    pid = int(provision["id"])
    first = request(conn, pid, "First", seats=3)
    second = request(conn, pid, "Second", seats=2)
    third = request(conn, pid, "Third", seats=1)
    fourth = request(conn, pid, "Fourth", seats=2)
    assert access.approve_request(conn, ACTOR, int(first["id"]))["status"] == "approved"
    # 1 seat left: Second (2) waitlists, Third (1) still fits when approved.
    assert access.approve_request(conn, ACTOR, int(second["id"]))["status"] == "waitlisted"
    assert access.approve_request(conn, ACTOR, int(third["id"]))["status"] == "approved"
    assert access.approve_request(conn, ACTOR, int(fourth["id"]))["status"] == "waitlisted"
    view = access.get_provision(conn, pid)
    assert view["seats_taken"] == 4
    assert view["seats_remaining"] == 0
    assert view["waitlisted_count"] == 2
    # Cancelling First frees 3: Second (2) promotes FIFO, then 1 left so
    # Fourth (2) stays waitlisted.
    cancelled = access.cancel_request(conn, ACTOR, int(first["id"]))
    assert cancelled["promoted_request_ids"] == [int(second["id"])]
    assert access.get_request(conn, int(second["id"]))["status"] == "approved"
    assert access.get_request(conn, int(fourth["id"]))["status"] == "waitlisted"
    # Cancelling Third frees 1 more; now Fourth fits exactly.
    cancelled = access.cancel_request(conn, ACTOR, int(third["id"]))
    assert cancelled["promoted_request_ids"] == [int(fourth["id"])]
    assert access.get_provision(conn, pid)["seats_remaining"] == 0
    with pytest.raises(StateError):
        access.cancel_request(conn, ACTOR, int(first["id"]))
    with pytest.raises(StateError):
        access.approve_request(conn, ACTOR, int(second["id"]))


def test_request_deadline_decline_and_fulfil(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    provision = captioned(conn, performance_id)
    pid = int(provision["id"])
    with pytest.raises(ConflictError):  # after the booking deadline
        access.add_request(
            conn,
            ACTOR,
            provision_id=pid,
            patron_name="Late",
            requested_at="2026-09-29T09:00",
        )
    early = access.add_request(
        conn,
        ACTOR,
        provision_id=pid,
        patron_name="Early",
        patron_email="Early@Example.com",
        requested_at="2026-09-28T16:59",
        party_size=3,
        seats_requested=2,
    )
    assert early["patron_email"] == "early@example.com"
    with pytest.raises(ValidationError):
        access.add_request(
            conn,
            ACTOR,
            provision_id=pid,
            patron_name="Bad",
            patron_email="not-an-email",
        )
    access.approve_request(conn, ACTOR, int(early["id"]))
    with pytest.raises(StateError):  # provision not confirmed yet
        access.fulfil_request(conn, ACTOR, int(early["id"]))
    with pytest.raises(StateError):  # approved requests cancel, not decline
        access.decline_request(conn, ACTOR, int(early["id"]), reason="no")
    spare = request(conn, pid, "Spare")
    with pytest.raises(ValidationError):  # decline needs a reason
        access.decline_request(conn, ACTOR, int(spare["id"]), reason=" ")
    declined = access.decline_request(
        conn, ACTOR, int(spare["id"]), reason="Duplicate of an earlier request"
    )
    assert declined["decline_reason"].startswith("Duplicate")
    access.set_provision_status(conn, ACTOR, pid, "confirmed")
    fulfilled = access.fulfil_request(conn, ACTOR, int(early["id"]))
    assert fulfilled["status"] == "fulfilled"
    assert access.get_provision(conn, pid)["seats_taken"] == 2
    assert len(access.list_requests(conn, provision_id=pid)) == 2
    assert len(access.list_requests(conn, status="declined")) == 1
    with pytest.raises(NotFoundError):
        access.get_request(conn, 999)


def _studio_performance(conn: sqlite3.Connection, starts_at: str) -> int:
    performance = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="OTHELLO",
        venue_code="GRAND",
        stage_code="STUDIO",
        starts_at=starts_at,
    )
    return int(performance["id"])


def test_equipment_overlap_rules(conn: sqlite3.Connection) -> None:
    make_house(conn)
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="studio", name="Studio")
    productions.add_production(
        conn, ACTOR, code="othello", title="Othello", runtime_minutes=90, intervals=0
    )
    productions.set_production_status(conn, ACTOR, "OTHELLO", "approved")
    main_id = add_performance(conn)  # 19:30 + 140m -> 21:50
    studio_id = _studio_performance(conn, "2026-10-01T20:00")  # overlaps main
    late_id = _studio_performance(conn, "2026-10-01T21:50")  # back-to-back
    pool = access.set_pool(conn, ACTOR, venue_code="GRAND", kind="headset", total_count=10)
    assert pool["total_count"] == 10
    main_prov = access.add_provision(
        conn,
        ACTOR,
        performance_id=main_id,
        kind="audio_described",
        capacity=10,
        provider_name="DescribeCo",
    )
    studio_prov = access.add_provision(
        conn,
        ACTOR,
        performance_id=studio_id,
        kind="audio_described",
        capacity=10,
        provider_name="DescribeCo",
    )
    late_prov = access.add_provision(
        conn,
        ACTOR,
        performance_id=late_id,
        kind="audio_described",
        capacity=10,
        provider_name="DescribeCo",
    )
    access.allocate_equipment(
        conn,
        ACTOR,
        provision_id=int(main_prov["id"]),
        equipment_kind="headset",
        quantity=7,
    )
    with pytest.raises(ConflictError):  # 7 committed overlapping, only 3 left
        access.allocate_equipment(
            conn,
            ACTOR,
            provision_id=int(studio_prov["id"]),
            equipment_kind="headset",
            quantity=4,
        )
    studio_alloc = access.allocate_equipment(
        conn,
        ACTOR,
        provision_id=int(studio_prov["id"]),
        equipment_kind="headset",
        quantity=3,
    )
    # Back-to-back with the main house: the same units can be reused.
    access.allocate_equipment(
        conn,
        ACTOR,
        provision_id=int(late_prov["id"]),
        equipment_kind="headset",
        quantity=10,
    )
    with pytest.raises(ConflictError):  # duplicate live allocation
        access.allocate_equipment(
            conn,
            ACTOR,
            provision_id=int(main_prov["id"]),
            equipment_kind="headset",
            quantity=1,
        )
    with pytest.raises(NotFoundError):  # no receiver pool at the venue
        access.allocate_equipment(
            conn,
            ACTOR,
            provision_id=int(main_prov["id"]),
            equipment_kind="receiver",
            quantity=1,
        )
    pools = access.list_pools(conn, venue_code="GRAND")
    assert pools[0]["peak_allocated"] == 10
    with pytest.raises(ConflictError):  # cannot shrink below peak
        access.set_pool(conn, ACTOR, venue_code="GRAND", kind="headset", total_count=9)
    resized = access.set_pool(conn, ACTOR, venue_code="GRAND", kind="headset", total_count=12)
    assert resized["total_count"] == 12
    released = access.release_equipment(conn, ACTOR, int(studio_alloc["id"]))
    assert released["status"] == "released"
    with pytest.raises(StateError):
        access.release_equipment(conn, ACTOR, int(studio_alloc["id"]))
    assert len(access.list_allocations(conn, status="allocated")) == 2


def test_coverage_unmet_and_upcoming(conn: sqlite3.Connection) -> None:
    make_house(conn)
    first = add_performance(conn, "2026-10-01T19:30")
    second = add_performance(conn, "2026-10-02T19:30")
    third = add_performance(conn, "2026-10-03T14:00")
    captioned(conn, first, capacity=2)
    access.add_provision(conn, ACTOR, performance_id=first, kind="relaxed", capacity=100)
    captioned(conn, second, capacity=2)
    report = access.coverage(conn, "HAMLET")
    assert report["performances_total"] == 3
    assert report["counts_by_kind"]["captioned"] == 2
    assert report["percent_by_kind"]["captioned"] == 66.7
    assert report["percent_by_kind"]["relaxed"] == 33.3
    assert report["performances"][2]["provision_kinds"] == []
    assert third > second > first
    # Unmet demand: one waitlisted, one declined.
    provision = access.list_provisions(conn, performance_id=first, kind="captioned")[0]
    pid = int(provision["id"])
    big = request(conn, pid, "Big Party", seats=2)
    waiting = request(conn, pid, "Waiting", seats=1)
    declined = request(conn, pid, "Declined", seats=1)
    access.approve_request(conn, ACTOR, int(big["id"]))
    access.approve_request(conn, ACTOR, int(waiting["id"]))
    access.decline_request(conn, ACTOR, int(declined["id"]), reason="No seats left")
    unmet = access.unmet_demand(conn)
    assert unmet["by_kind"]["captioned"]["waitlisted_requests"] == 1
    assert unmet["by_kind"]["captioned"]["waitlisted_seats"] == 1
    assert unmet["by_kind"]["captioned"]["declined_requests"] == 1
    # Upcoming unconfirmed within the window; confirming removes it.
    upcoming = access.upcoming_unconfirmed(conn, as_of="2026-09-25T00:00", within_days=14)
    assert {row["kind"] for row in upcoming} == {"captioned", "relaxed"}
    access.set_provision_status(conn, ACTOR, pid, "confirmed")
    upcoming = access.upcoming_unconfirmed(conn, as_of="2026-09-25T00:00", within_days=14)
    # The first captioned provision is confirmed; the second performance's
    # captioned provision and the relaxed one are still planned.
    assert pid not in {row["id"] for row in upcoming}
    assert {row["kind"] for row in upcoming} == {"captioned", "relaxed"}
    assert access.upcoming_unconfirmed(conn, as_of="2026-09-01T00:00", within_days=7) == []
    with pytest.raises(ValidationError):
        access.upcoming_unconfirmed(conn, as_of="2026-09-25T00:00", within_days=-1)


def test_access_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", CURTAIN) == 0
    assert (
        run(
            "access",
            "provision-add",
            "1",
            "captioned",
            "2",
            "--provider",
            "CaptionCo",
            "--booking-deadline",
            "2026-09-28T17:00",
        )
        == 0
    )
    assert run("access", "provision-add", "1", "touch_tour", "10") == 2
    assert (
        run(
            "access",
            "provision-add",
            "1",
            "touch_tour",
            "10",
            "--start-offset-minutes",
            "60",
        )
        == 0
    )
    assert run("access", "provision-list", "--performance", "1") == 0
    assert run("access", "provision-show", "1") == 0
    assert run("access", "request-add", "1", "Nadia", "--seats", "2") == 0
    assert run("access", "request-add", "1", "Omar", "--seats", "1") == 0
    assert run("access", "request-approve", "1") == 0
    assert run("access", "request-approve", "2") == 0  # waitlisted
    assert run("access", "request-list", "--status", "waitlisted") == 0
    assert run("access", "unmet") == 0
    assert run("access", "request-cancel", "1") == 0  # promotes Omar
    out = capsys.readouterr().out
    assert "Promoted from the waitlist: #2" in out
    assert run("access", "provision-status", "1", "confirmed") == 0
    assert run("access", "request-fulfil", "2") == 0
    assert run("access", "request-add", "1", "Spare") == 0
    assert run("access", "request-decline", "3", "--reason", "Duplicate") == 0
    assert run("access", "pool-set", "GRAND", "headset", "10") == 0
    assert run("access", "pool-list", "--venue", "GRAND") == 0
    assert run("access", "allocate", "1", "headset", "4") == 0
    assert run("access", "allocations", "--provision", "1") == 0
    assert run("access", "release", "1") == 0
    assert run("access", "coverage", "HAMLET") == 0
    assert run("access", "upcoming", "2026-09-25T00:00") == 0
    assert run("access", "provision-status", "2", "cancelled") == 0
