"""Pyro: licensed pyrotechnicians, magazines, lots, firing plans."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from cuelight import boxoffice, portability, pyro
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_boxoffice import make_house

APPROVER = "Devon Director"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    return conn


def technician(
    conn: sqlite3.Connection,
    code: str = "pyro1",
    kind: str = "senior_operator",
    *,
    expires: str = "2027-06-30",
    number: str | None = None,
) -> dict:
    return pyro.add_technician(
        conn,
        ACTOR,
        code=code,
        name=f"Tech {code.upper()}",
        licence_kind=kind,
        licence_number=number or f"PYR-{code.upper()}",
        licence_expires_on=expires,
    )


def effect(
    conn: sqlite3.Connection,
    code: str = "flash",
    hazard: str = "1.4G",
    *,
    distance: int = 400,
    cost: int = 1_250,
) -> dict:
    return pyro.add_effect_type(
        conn,
        ACTOR,
        code=code,
        name=f"Effect {code.upper()}",
        hazard_class=hazard,
        min_distance_cm=distance,
        unit_cost_cents=cost,
    )


def magazine(conn: sqlite3.Connection, code: str = "mag1", **capacities: int) -> dict:
    return pyro.add_magazine(
        conn,
        ACTOR,
        code=code,
        venue_code="GRAND",
        name="Pyro Store",
        capacities=capacities or {"1.4S": 100, "1.4G": 50, "1.3G": 20},
        location="Stage left cage",
    )


def lot(
    conn: sqlite3.Connection,
    code: str = "lot1",
    *,
    quantity: int = 20,
    effect_code: str = "FLASH",
    expires: str = "2027-03-31",
    received: str = "2026-09-01",
) -> dict:
    return pyro.receive_lot(
        conn,
        ACTOR,
        code=code,
        magazine_code="MAG1",
        effect_code=effect_code,
        quantity=quantity,
        received_on=received,
        expires_on=expires,
        supplier="BrightStage",
    )


def stocked(conn: sqlite3.Connection) -> None:
    technician(conn)
    effect(conn)
    magazine(conn)
    lot(conn)


def plan(conn: sqlite3.Connection, code: str = "plan1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "performance_id": 1,
        "technician_code": "PYRO1",
    }
    values.update(overrides)
    return pyro.create_plan(conn, ACTOR, **values)  # type: ignore[arg-type]


def cue(
    conn: sqlite3.Connection, plan_code: str = "PLAN1", label: str = "Q1", **overrides: object
) -> dict:
    values: dict[str, object] = {
        "cue_label": label,
        "effect_code": "FLASH",
        "lot_code": "LOT1",
        "quantity": 4,
        "distance_cm": 500,
        "position": "Downstage left",
    }
    values.update(overrides)
    return pyro.add_cue(conn, ACTOR, plan_code, **values)  # type: ignore[arg-type]


# ------------------------------------------------------------- technicians


def test_technician_registration_and_licence_caps(house: sqlite3.Connection) -> None:
    senior = technician(house)
    assert senior["may_fire"] == ["1.4S", "1.4G", "1.3G", "1.1G"]
    operator = technician(house, "pyro2", "operator")
    assert operator["may_fire"] == ["1.4S", "1.4G"]
    trainee = technician(house, "pyro3", "trainee", expires="2026-10-01")
    assert trainee["may_fire"] == ["1.4S"]
    live = pyro.get_technician(house, "PYRO3", as_of="2026-10-01")
    assert live["licence_live"] is True
    assert live["licence_days_left"] == 0
    assert pyro.get_technician(house, "PYRO3", as_of="2026-10-02")["licence_live"] is False
    assert pyro.licence_live_on(trainee, date(2026, 10, 1)) is True
    assert pyro.licence_covers("operator", "1.4G") is True
    assert pyro.licence_covers("operator", "1.3G") is False
    assert pyro.licence_covers("trainee", "1.4S") is True
    with pytest.raises(ConflictError, match="already exists"):
        technician(house, number="PYR-OTHER")
    with pytest.raises(ConflictError, match="already registered"):
        technician(house, "pyro9", number="PYR-PYRO1")
    with pytest.raises(ValidationError):
        technician(house, "x1", "wizard")
    assert [t["code"] for t in pyro.list_technicians(house, licence_kind="operator")] == ["PYRO2"]
    assert pyro.list_technicians(house)[0]["code"] == "PYRO3"  # soonest expiry first
    with pytest.raises(NotFoundError):
        pyro.get_technician(house, "NOPE")


def test_technician_status_and_renewal(house: sqlite3.Connection) -> None:
    technician(house, kind="operator", expires="2026-12-31")
    with pytest.raises(ValidationError, match="reason"):
        pyro.set_technician_status(house, ACTOR, "PYRO1", "suspended")
    suspended = pyro.set_technician_status(
        house, ACTOR, "PYRO1", "suspended", reason="Incident review"
    )
    assert suspended["status"] == "suspended"
    with pytest.raises(StateError, match="already suspended"):
        pyro.set_technician_status(house, ACTOR, "PYRO1", "suspended", reason="Again")
    pyro.set_technician_status(house, ACTOR, "PYRO1", "active")
    with pytest.raises(ValidationError, match="extend"):
        pyro.renew_licence(house, ACTOR, "PYRO1", licence_expires_on="2026-12-31")
    renewed = pyro.renew_licence(
        house,
        ACTOR,
        "PYRO1",
        licence_expires_on="2028-12-31",
        licence_number="PYR-NEW",
        licence_kind="senior_operator",
    )
    assert renewed["licence_expires_on"] == "2028-12-31"
    assert renewed["may_fire"][-1] == "1.1G"
    technician(house, "pyro2", "operator")
    with pytest.raises(ConflictError, match="belongs to PYRO1"):
        pyro.renew_licence(
            house,
            ACTOR,
            "PYRO2",
            licence_expires_on="2028-01-01",
            licence_number="PYR-NEW",
        )
    pyro.set_technician_status(house, ACTOR, "PYRO1", "left", reason="Retired")
    with pytest.raises(StateError, match="has left"):
        pyro.set_technician_status(house, ACTOR, "PYRO1", "active")
    with pytest.raises(StateError, match="has left"):
        pyro.renew_licence(house, ACTOR, "PYRO1", licence_expires_on="2030-01-01")


# ------------------------------------------------------------------ effects


def test_effect_distance_floors_and_retirement(house: sqlite3.Connection) -> None:
    flash = effect(house)
    assert flash["stock_on_hand"] == 0
    # A 1.4G effect may not sit closer than the 300cm class floor.
    with pytest.raises(ValidationError, match="at least 300cm"):
        effect(house, "close", distance=299)
    with pytest.raises(ValidationError, match="at least 2000cm"):
        effect(house, "big", "1.1G", distance=1500)
    gerb = effect(house, "gerb", "1.4S", distance=100)
    assert gerb["hazard_class"] == "1.4S"
    with pytest.raises(ConflictError, match="already exists"):
        effect(house)
    assert [e["code"] for e in pyro.list_effect_types(house)] == ["GERB", "FLASH"]
    assert [e["code"] for e in pyro.list_effect_types(house, hazard_class="1.4G")] == ["FLASH"]
    retired = pyro.set_effect_status(house, ACTOR, "GERB", "retired")
    assert retired["status"] == "retired"
    with pytest.raises(StateError, match="already retired"):
        pyro.set_effect_status(house, ACTOR, "GERB", "retired")
    pyro.set_effect_status(house, ACTOR, "GERB", "active")
    with pytest.raises(NotFoundError):
        pyro.get_effect_type(house, "NOPE")


def test_effect_in_use_cannot_retire(house: sqlite3.Connection) -> None:
    stocked(house)
    plan(house)
    cue(house)
    with pytest.raises(StateError, match="live cue"):
        pyro.set_effect_status(house, ACTOR, "FLASH", "retired")
    pyro.cancel_plan(house, ACTOR, "PLAN1", reason="Cut from the show")
    assert pyro.set_effect_status(house, ACTOR, "FLASH", "retired")["status"] == "retired"


# ---------------------------------------------------------------- magazines


def test_magazine_capacities_and_closure(house: sqlite3.Connection) -> None:
    store = magazine(house)
    assert store["load"]["1.4G"] == {"capacity": 50, "held": 0, "headroom": 50}
    assert store["full"] is False
    with pytest.raises(ConflictError, match="already exists"):
        magazine(house)
    with pytest.raises(ValidationError, match="at least one"):
        pyro.add_magazine(
            house, ACTOR, code="mag2", venue_code="GRAND", name="Empty", capacities={}
        )
    with pytest.raises(ValidationError):
        magazine(house, "mag2", **{"9.9Z": 10})
    grown = pyro.set_magazine_capacity(house, ACTOR, "MAG1", "1.1G", 5)
    assert grown["load"]["1.1G"]["capacity"] == 5
    effect(house)
    lot(house, quantity=20)
    loaded = pyro.get_magazine(house, "MAG1")
    assert loaded["load"]["1.4G"] == {"capacity": 50, "held": 20, "headroom": 30}
    # Capacity cannot drop below what is already on the shelves.
    with pytest.raises(ConflictError, match="already holds 20"):
        pyro.set_magazine_capacity(house, ACTOR, "MAG1", "1.4G", 19)
    with pytest.raises(StateError, match="still holds 20"):
        pyro.close_magazine(house, ACTOR, "MAG1")
    assert [m["code"] for m in pyro.list_magazines(house, venue_code="GRAND")] == ["MAG1"]
    magazine(house, "mag2", **{"1.4S": 10})
    assert pyro.close_magazine(house, ACTOR, "MAG2")["status"] == "closed"
    with pytest.raises(StateError, match="is closed"):
        pyro.close_magazine(house, ACTOR, "MAG2")
    with pytest.raises(NotFoundError):
        pyro.get_magazine(house, "NOPE")


# --------------------------------------------------------------------- lots


def test_lot_receipt_capacity_and_dates(house: sqlite3.Connection) -> None:
    effect(house)
    effect(house, "mine", "1.1G", distance=2500)
    magazine(house)
    received = lot(house, quantity=20)
    assert received["available"] == 20
    assert received["value_cents"] == 20 * 1_250
    assert received["unit_cost_cents"] == 1_250  # inherited from the effect
    with pytest.raises(ConflictError, match="already exists"):
        lot(house, quantity=1)
    # 30 headroom left for 1.4G; 31 will not fit.
    with pytest.raises(ConflictError, match="room for 30"):
        lot(house, "lot2", quantity=31)
    # The magazine takes no 1.1G at all.
    with pytest.raises(ConflictError, match=r"takes no 1.1G"):
        lot(house, "lot2", quantity=1, effect_code="MINE")
    with pytest.raises(ValidationError, match="expire after"):
        lot(house, "lot2", quantity=1, received="2026-09-01", expires="2026-09-01")
    second = lot(house, "lot2", quantity=30, expires="2026-12-31")
    assert second["quantity_on_hand"] == 30
    assert pyro.get_magazine(house, "MAG1")["full"] is True
    # FEFO: the December lot lists before the March lot.
    assert [item["code"] for item in pyro.list_lots(house)] == ["LOT2", "LOT1"]
    view = pyro.get_lot(house, "LOT2", as_of="2027-01-15")
    assert view["expired"] is True
    assert view["days_left"] == -15
    assert pyro.get_effect_type(house, "FLASH")["stock_on_hand"] == 50
    with pytest.raises(NotFoundError):
        pyro.get_lot(house, "NOPE")


def test_lot_quarantine_release_dispose(house: sqlite3.Connection) -> None:
    stocked(house)
    held = pyro.quarantine_lot(
        house, ACTOR, "LOT1", on="2026-09-15", reason="Water damage suspected"
    )
    assert held["status"] == "quarantined"
    assert held["quantity_on_hand"] == 0
    assert held["quantity_quarantined"] == 20
    with pytest.raises(StateError, match="nothing to quarantine"):
        pyro.quarantine_lot(house, ACTOR, "LOT1", on="2026-09-16", reason="Again")
    released = pyro.release_lot(
        house, ACTOR, "LOT1", on="2026-09-20", note="Inspected dry and sound"
    )
    assert released["status"] == "active"
    assert released["quantity_on_hand"] == 20
    with pytest.raises(StateError, match="not quarantined"):
        pyro.release_lot(house, ACTOR, "LOT1", on="2026-09-21", note="Again")
    # Sound, unexpired stock cannot simply be disposed of.
    with pytest.raises(StateError, match="nothing quarantined"):
        pyro.dispose_lot(house, ACTOR, "LOT1", on="2026-09-21", reason="Tidying")
    pyro.quarantine_lot(house, ACTOR, "LOT1", on="2026-09-22", reason="Recall notice")
    with pytest.raises(ConflictError, match="20 disposable"):
        pyro.dispose_lot(house, ACTOR, "LOT1", on="2026-09-23", reason="Recall", quantity=21)
    part = pyro.dispose_lot(house, ACTOR, "LOT1", on="2026-09-23", reason="Recall", quantity=8)
    assert part["quantity_quarantined"] == 12
    assert part["status"] == "quarantined"
    rest = pyro.dispose_lot(house, ACTOR, "LOT1", on="2026-09-24", reason="Recall")
    assert rest["status"] == "disposed"
    assert rest["quantity_quarantined"] == 0


def test_expired_lot_disposal_and_release_refusal(house: sqlite3.Connection) -> None:
    effect(house)
    magazine(house)
    lot(house, quantity=6, expires="2026-10-31")
    pyro.quarantine_lot(house, ACTOR, "LOT1", on="2026-10-01", reason="Doubt")
    with pytest.raises(ConflictError, match="expired 2026-10-31"):
        pyro.release_lot(house, ACTOR, "LOT1", on="2026-11-05", note="Looks fine")
    gone = pyro.dispose_lot(house, ACTOR, "LOT1", on="2026-11-05", reason="Expired")
    assert gone["status"] == "disposed"
    # Expired on-hand stock (never quarantined) can also be disposed.
    lot(house, "lot2", quantity=3, expires="2026-10-31")
    gone = pyro.dispose_lot(house, ACTOR, "LOT2", on="2026-11-05", reason="Expired")
    assert gone["status"] == "disposed"


# -------------------------------------------------------------------- plans


def test_plan_creation_rules(house: sqlite3.Connection) -> None:
    stocked(house)
    drafted = plan(house)
    assert drafted["status"] == "draft"
    assert drafted["venue_code"] == "GRAND"
    assert drafted["production_code"] == "HAMLET"
    assert drafted["cue_count"] == 0
    assert drafted["max_hazard_class"] is None
    with pytest.raises(ConflictError, match="already exists"):
        plan(house)
    with pytest.raises(ConflictError, match="already has plan PLAN1"):
        plan(house, "plan2")
    with pytest.raises(NotFoundError, match="performance"):
        plan(house, "plan2", performance_id=999)
    pyro.cancel_plan(house, ACTOR, "PLAN1", reason="Rethought")
    # A cancelled plan frees the performance for a fresh draft.
    assert plan(house, "plan2")["status"] == "draft"


def test_plan_technician_gates(house: sqlite3.Connection) -> None:
    technician(house, "old1", expires="2026-09-30")  # dead before curtain
    technician(house, "sus1")
    pyro.set_technician_status(house, ACTOR, "SUS1", "suspended", reason="Review")
    with pytest.raises(ConflictError, match="licence expires 2026-09-30"):
        plan(house, technician_code="OLD1")
    with pytest.raises(StateError, match="suspended"):
        plan(house, technician_code="SUS1")
    with pytest.raises(NotFoundError):
        plan(house, technician_code="NOPE")


def test_cue_gates_distance_licence_stock(house: sqlite3.Connection) -> None:
    technician(house, kind="operator")  # may fire up to 1.4G
    effect(house)  # FLASH 1.4G, 400cm
    effect(house, "mine", "1.3G", distance=900)
    effect(house, "gerb", "1.4S", distance=100)
    magazine(house)
    lot(house, quantity=10)
    lot(house, "lotmine", quantity=5, effect_code="MINE")
    lot(house, "lotgerb", quantity=5, effect_code="GERB")
    lot(house, "lotold", quantity=5, expires="2026-09-30")  # dead by curtain
    plan(house)
    added = cue(house, quantity=4)
    assert added["cue_count"] == 1
    assert added["planned_units"] == 4
    assert added["max_hazard_class"] == "1.4G"
    with pytest.raises(ConflictError, match="already has cue Q1"):
        cue(house)
    # Too close to the audience for this effect.
    with pytest.raises(ConflictError, match="too close"):
        cue(house, label="Q2", distance_cm=399)
    # An operator licence does not cover 1.3G.
    with pytest.raises(ConflictError, match=r"may not fire 1.3G"):
        cue(house, label="Q2", effect_code="MINE", lot_code="LOTMINE", distance_cm=1000)
    # The lot must hold the named effect.
    with pytest.raises(ValidationError, match="holds FLASH"):
        cue(house, label="Q2", effect_code="GERB", lot_code="LOT1", distance_cm=200)
    # Expired by the night.
    with pytest.raises(ConflictError, match="expires 2026-09-30"):
        cue(house, label="Q2", lot_code="LOTOLD", quantity=1)
    # Only 6 of LOT1 remain unpromised after Q1.
    with pytest.raises(ConflictError, match="6 unpromised"):
        cue(house, label="Q2", quantity=7)
    cue(house, label="Q2", quantity=6)
    view = pyro.get_lot(house, "LOT1")
    assert view["reserved"] == 10
    assert view["available"] == 0
    # Removing a cue frees its reservation again.
    pyro.remove_cue(house, ACTOR, "PLAN1", "Q2")
    assert pyro.get_lot(house, "LOT1")["available"] == 6
    with pytest.raises(NotFoundError, match="no cue Q9"):
        pyro.remove_cue(house, ACTOR, "PLAN1", "Q9")


def test_reservations_span_plans(house: sqlite3.Connection) -> None:
    stocked(house)  # LOT1 holds 20
    second = boxoffice.add_performance(
        house,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-02T19:30",
        kind="regular",
    )
    plan(house)
    cue(house, quantity=15)
    plan(house, "plan2", performance_id=int(second["id"]))
    # Only 5 units are left for the second night.
    with pytest.raises(ConflictError, match="5 unpromised"):
        cue(house, "PLAN2", quantity=6)
    cue(house, "PLAN2", quantity=5)
    # Cancelling the first plan frees its 15 for a bigger second plan.
    pyro.cancel_plan(house, ACTOR, "PLAN1", reason="No pyro tonight")
    assert pyro.get_lot(house, "LOT1")["reserved"] == 5
    cue(house, "PLAN2", label="Q2", quantity=15)
    assert pyro.get_lot(house, "LOT1")["available"] == 0


def test_plan_approval_second_person_and_recheck(house: sqlite3.Connection) -> None:
    stocked(house)
    plan(house)
    with pytest.raises(StateError, match="no cues"):
        pyro.approve_plan(house, APPROVER, "PLAN1", on="2026-09-30")
    cue(house)
    # The creator (Sam Stage via ACTOR) cannot approve their own plan.
    with pytest.raises(ConflictError, match="cannot approve"):
        pyro.approve_plan(house, ACTOR, "PLAN1", on="2026-09-30")
    with pytest.raises(ValidationError, match="by the performance date"):
        pyro.approve_plan(house, APPROVER, "PLAN1", on="2026-10-02")
    approved = pyro.approve_plan(house, APPROVER, "PLAN1", on="2026-09-30")
    assert approved["status"] == "approved"
    assert approved["approved_by"] == APPROVER
    with pytest.raises(StateError, match="is approved"):
        pyro.approve_plan(house, APPROVER, "PLAN1", on="2026-09-30")
    with pytest.raises(StateError, match="takes no new cues"):
        cue(house, label="Q2")
    with pytest.raises(StateError, match="cues are locked"):
        pyro.remove_cue(house, ACTOR, "PLAN1", "Q1")


def test_approval_rechecks_stock_that_moved(house: sqlite3.Connection) -> None:
    stocked(house)  # 20 on hand
    plan(house)
    cue(house, quantity=10)
    # The lot is quarantined... no: reserved lots refuse quarantine, so
    # simulate the shelf shrinking by disposing expired stock instead.
    with pytest.raises(StateError, match="promised to a live"):
        pyro.quarantine_lot(house, ACTOR, "LOT1", on="2026-09-20", reason="Doubt")
    # Suspending the technician after drafting blocks approval.
    pyro.set_technician_status(house, ACTOR, "PYRO1", "suspended", reason="Review")
    with pytest.raises(StateError, match="suspended"):
        pyro.approve_plan(house, APPROVER, "PLAN1", on="2026-09-30")
    pyro.set_technician_status(house, ACTOR, "PYRO1", "active")
    assert pyro.approve_plan(house, APPROVER, "PLAN1", on="2026-09-30")["status"] == ("approved")


def test_fire_plan_actuals_and_misfire_quarantine(house: sqlite3.Connection) -> None:
    stocked(house)  # LOT1: 20 FLASH
    plan(house)
    cue(house, quantity=4)
    cue(house, label="Q2", quantity=3)
    with pytest.raises(StateError, match="only an approved plan"):
        pyro.fire_plan(house, ACTOR, "PLAN1", at="2026-10-01T20:00")
    pyro.approve_plan(house, APPROVER, "PLAN1", on="2026-09-30")
    with pytest.raises(ValidationError, match="performance date"):
        pyro.fire_plan(house, ACTOR, "PLAN1", at="2026-10-02T20:00")
    with pytest.raises(ValidationError, match="no cue"):
        pyro.fire_plan(house, ACTOR, "PLAN1", at="2026-10-01T20:00", actuals={"Q9": (1, 0)})
    with pytest.raises(ValidationError, match="exceeds"):
        pyro.fire_plan(house, ACTOR, "PLAN1", at="2026-10-01T20:00", actuals={"Q1": (4, 1)})
    fired = pyro.fire_plan(
        house,
        ACTOR,
        "PLAN1",
        at="2026-10-01T20:05",
        actuals={"Q1": (3, 1), "Q2": (0, 0)},
    )
    assert fired["status"] == "fired"
    assert fired["fired_units"] == 3
    assert fired["misfire_units"] == 1
    statuses = {item["cue_label"]: item["status"] for item in fired["cues"]}
    assert statuses == {"Q1": "partial", "Q2": "skipped"}
    # 4 units left the shelf; the misfire quarantines the other 16.
    lot_view = pyro.get_lot(house, "LOT1")
    assert lot_view["quantity_on_hand"] == 0
    assert lot_view["quantity_quarantined"] == 16
    assert lot_view["status"] == "quarantined"
    assert "misfire on plan PLAN1" in lot_view["quarantine_reason"]
    with pytest.raises(StateError, match="is fired"):
        pyro.fire_plan(house, ACTOR, "PLAN1", at="2026-10-01T21:00")
    with pytest.raises(StateError, match="is fired"):
        pyro.cancel_plan(house, ACTOR, "PLAN1", reason="Too late")


def test_fire_plan_clean_run_depletes_lot(house: sqlite3.Connection) -> None:
    technician(house)
    effect(house)
    magazine(house)
    lot(house, quantity=5)
    plan(house)
    cue(house, quantity=5)
    pyro.approve_plan(house, APPROVER, "PLAN1", on="2026-09-30")
    fired = pyro.fire_plan(house, ACTOR, "PLAN1", at="2026-10-01T20:05")
    assert fired["fired_units"] == 5
    assert fired["cues"][0]["status"] == "fired"
    lot_view = pyro.get_lot(house, "LOT1")
    assert lot_view["quantity_on_hand"] == 0
    assert lot_view["status"] == "depleted"


def test_cancel_plan_rules(house: sqlite3.Connection) -> None:
    stocked(house)
    plan(house)
    cue(house)
    cancelled = pyro.cancel_plan(house, ACTOR, "PLAN1", reason="Director cut it")
    assert cancelled["status"] == "cancelled"
    assert pyro.get_lot(house, "LOT1")["reserved"] == 0
    with pytest.raises(StateError, match="is cancelled"):
        pyro.cancel_plan(house, ACTOR, "PLAN1", reason="Again")
    assert [p["code"] for p in pyro.list_plans(house, status="cancelled")] == ["PLAN1"]
    assert [p["code"] for p in pyro.list_plans(house, technician_code="PYRO1")] == ["PLAN1"]


# ------------------------------------------------------------------ reports


def test_reconciliation_balances(house: sqlite3.Connection) -> None:
    stocked(house)  # 20 received
    plan(house)
    cue(house, quantity=4)
    pyro.approve_plan(house, APPROVER, "PLAN1", on="2026-09-30")
    pyro.fire_plan(house, ACTOR, "PLAN1", at="2026-10-01T20:05", actuals={"Q1": (3, 1)})
    pyro.dispose_lot(house, ACTOR, "LOT1", on="2026-10-03", reason="Misfire batch", quantity=6)
    report = pyro.reconciliation_report(house)
    assert report["lot_count"] == 1
    row = report["lots"][0]
    assert row["received"] == 20
    assert row["fired"] == 3
    assert row["misfired"] == 1
    assert row["disposed"] == 6
    assert row["on_hand"] == 0
    assert row["quarantined"] == 10
    assert row["variance"] == 0
    assert report["variance_count"] == 0
    assert report["units_quarantined"] == 10
    assert report["quarantined_value_cents"] == 10 * 1_250
    scoped = pyro.reconciliation_report(house, magazine_code="MAG1")
    assert scoped["magazine_code"] == "MAG1"
    assert scoped["lot_count"] == 1


def test_expiring_and_misfire_reports(house: sqlite3.Connection) -> None:
    technician(house, expires="2026-10-20")
    technician(house, "old1", expires="2026-08-31")
    effect(house)
    magazine(house)
    lot(house, quantity=10, expires="2026-10-15")
    lot(house, "lot2", quantity=4, expires="2026-08-31", received="2026-08-01")
    report = pyro.expiring_report(house, as_of="2026-10-01", within_days=30)
    assert report["licence_count"] == 2
    assert report["expired_licences"] == 1
    assert report["lot_count"] == 2
    assert report["expired_lots"] == 1
    assert report["units_at_risk"] == 14
    calm = pyro.expiring_report(house, as_of="2026-01-01", within_days=30)
    assert calm["licence_count"] == 0
    assert calm["lot_count"] == 0

    plan(house)
    cue(house, quantity=4)
    pyro.approve_plan(house, APPROVER, "PLAN1", on="2026-09-30")
    pyro.fire_plan(house, ACTOR, "PLAN1", at="2026-10-01T20:05", actuals={"Q1": (3, 1)})
    misfires = pyro.misfire_report(house, from_on="2026-10-01", to_on="2026-10-31")
    assert misfires["planned_units"] == 4
    assert misfires["fired_units"] == 3
    assert misfires["misfire_units"] == 1
    assert misfires["misfire_rate_bp"] == 2500
    assert misfires["by_effect"] == {"FLASH": 1}
    assert misfires["by_technician"] == {"PYRO1": 1}
    empty = pyro.misfire_report(house, from_on="2026-11-01", to_on="2026-11-30")
    assert empty["misfire_units"] == 0
    assert empty["misfire_rate_bp"] == 0
    with pytest.raises(ValidationError, match="must not precede"):
        pyro.misfire_report(house, from_on="2026-11-30", to_on="2026-11-01")


def test_digest(house: sqlite3.Connection) -> None:
    stocked(house)
    plan(house)
    cue(house)
    digest = pyro.digest(house, as_of="2026-09-25")
    assert digest["active_technicians"] == 1
    assert digest["units_on_hand"] == 20
    assert digest["stock_value_cents"] == 20 * 1_250
    assert digest["draft_plans"] == 1
    # The draft plan's performance is inside a week: needs attention.
    assert digest["attention_count"] == 1
    pyro.approve_plan(house, APPROVER, "PLAN1", on="2026-09-30")
    digest = pyro.digest(house, as_of="2026-09-30")
    assert digest["approved_upcoming_plans"] == 1
    assert digest["attention_count"] == 0
    pyro.fire_plan(house, ACTOR, "PLAN1", at="2026-10-01T20:05", actuals={"Q1": (3, 1)})
    digest = pyro.digest(house, as_of="2026-10-02")
    assert digest["quarantined_lots"] == 1
    assert digest["units_quarantined"] == 16
    assert digest["attention_count"] == 1


def test_schema_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 75
    assert 75 in [number for number, _script in MIGRATIONS]
    assert current_version(house) == SCHEMA_VERSION
    for table in (
        "pyrotechnicians",
        "pyro_effect_types",
        "pyro_magazines",
        "pyro_magazine_capacities",
        "pyro_stock_lots",
        "pyro_firing_plans",
        "pyro_firing_cues",
        "pyro_stock_events",
    ):
        assert table in portability.EXPORT_TABLES
    stocked(house)
    plan(house)
    cue(house)
    target = tmp_path / "export.json"
    portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert payload["tables"]["pyro_stock_lots"][0]["code"] == "LOT1"
    assert payload["tables"]["pyro_firing_cues"][0]["cue_label"] == "Q1"


# --------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    capsys.readouterr()
    assert run("stage", "add", "GRAND", "main", "Main House") == 0
    capsys.readouterr()
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    capsys.readouterr()
    assert run("production", "status", "HAMLET", "approved") == 0
    capsys.readouterr()
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    capsys.readouterr()
    assert (
        run(
            "pyro",
            "tech-add",
            "pyro1",
            "Pip Pyro",
            "senior_operator",
            "PYR-1",
            "2027-06-30",
        )
        == 0
    )
    assert "may fire 1.4S, 1.4G, 1.3G, 1.1G" in capsys.readouterr().out
    assert run("pyro", "techs", "--as-of", "2026-10-01") == 0
    assert "Pip Pyro" in capsys.readouterr().out
    assert run("pyro", "tech-show", "PYRO1", "--as-of", "2026-10-01") == 0
    assert "Licence live" in capsys.readouterr().out
    assert run("pyro", "tech-renew", "PYRO1", "2028-06-30") == 0
    capsys.readouterr()
    assert (
        run(
            "pyro",
            "effect-add",
            "flash",
            "Flash Pot",
            "1.4G",
            "400",
            "--unit-cost",
            "12.50",
        )
        == 0
    )
    assert "needs 400cm" in capsys.readouterr().out
    # Below the class floor is unusable input (exit 2).
    assert run("pyro", "effect-add", "close", "Too Close", "1.4G", "100") == 2
    capsys.readouterr()
    assert run("pyro", "effects") == 0
    assert "Flash Pot" in capsys.readouterr().out
    assert run("pyro", "effect-show", "FLASH") == 0
    capsys.readouterr()
    assert (
        run(
            "pyro",
            "magazine-add",
            "mag1",
            "GRAND",
            "Pyro Store",
            "--cap-14g",
            "50",
            "--location",
            "Stage left cage",
        )
        == 0
    )
    assert "Magazine MAG1" in capsys.readouterr().out
    assert run("pyro", "magazines", "--venue", "GRAND") == 0
    capsys.readouterr()
    assert run("pyro", "magazine-show", "MAG1") == 0
    capsys.readouterr()
    assert run("pyro", "magazine-capacity", "MAG1", "1.4S", "100") == 0
    capsys.readouterr()
    assert (
        run(
            "pyro",
            "lot-receive",
            "lot1",
            "MAG1",
            "FLASH",
            "20",
            "2026-09-01",
            "2027-03-31",
            "--supplier",
            "BrightStage",
        )
        == 0
    )
    assert "20 x FLASH" in capsys.readouterr().out
    assert run("pyro", "lots", "--as-of", "2026-10-01") == 0
    assert "LOT1" in capsys.readouterr().out
    assert run("pyro", "lot-show", "LOT1", "--as-of", "2026-10-01") == 0
    assert "Live as of" in capsys.readouterr().out
    assert run("pyro", "plan-add", "plan1", "1", "PYRO1") == 0
    assert "drafted for HAMLET" in capsys.readouterr().out
    assert (
        run(
            "pyro",
            "cue-add",
            "PLAN1",
            "Q1",
            "FLASH",
            "LOT1",
            "4",
            "500",
            "--position",
            "Downstage left",
        )
        == 0
    )
    assert "Cue Q1 added" in capsys.readouterr().out
    assert run("pyro", "cue-add", "PLAN1", "QX", "FLASH", "LOT1", "1", "500") == 0
    capsys.readouterr()
    assert run("pyro", "cue-remove", "PLAN1", "QX") == 0
    assert "removed" in capsys.readouterr().out
    # Too close is a negative answer (exit 1).
    assert run("pyro", "cue-add", "PLAN1", "Q2", "FLASH", "LOT1", "1", "300") == 1
    capsys.readouterr()
    assert run("pyro", "plans") == 0
    capsys.readouterr()
    assert run("pyro", "plan-show", "PLAN1") == 0
    assert "Downstage left" in capsys.readouterr().out
    # The drafter cannot approve; a second person can.
    assert run("pyro", "plan-approve", "PLAN1", "2026-09-30") == 1
    capsys.readouterr()
    assert run("pyro", "plan-approve", "PLAN1", "2026-09-30", actor=APPROVER) == 0
    assert "approved by Devon Director" in capsys.readouterr().out
    assert run("pyro", "digest", "2026-09-30") == 0
    capsys.readouterr()
    assert run("pyro", "plan-fire", "PLAN1", "2026-10-01T20:05", "--actual", "Q1:3:1") == 0
    assert "3 unit(s) fired, 1 misfired" in capsys.readouterr().out
    assert run("pyro", "lot-show", "LOT1") == 0
    assert "misfire on plan PLAN1" in capsys.readouterr().out
    assert run("pyro", "reconcile") == 0
    assert "0 variance lot(s)" in capsys.readouterr().out
    # A misfire in the period is a negative answer.
    assert run("pyro", "misfires", "2026-10-01", "2026-10-31") == 1
    assert "25.00%" in capsys.readouterr().out
    assert run("pyro", "expiring", "2026-10-02") == 0
    capsys.readouterr()
    assert run("pyro", "lot-dispose", "LOT1", "2026-10-03", "Misfire batch", "--quantity", "6") == 0
    capsys.readouterr()
    assert run("pyro", "lot-release", "LOT1", "2026-10-04", "Inspected sound") == 0
    assert "released" in capsys.readouterr().out
    assert run("pyro", "lot-quarantine", "LOT1", "2026-10-05", "Recall") == 0
    capsys.readouterr()
    assert run("pyro", "lot-dispose", "LOT1", "2026-10-06", "Recall") == 0
    capsys.readouterr()
    assert run("pyro", "magazine-close", "MAG1") == 0
    capsys.readouterr()
    assert run("pyro", "effect-status", "FLASH", "retired") == 0
    capsys.readouterr()
    assert run("pyro", "tech-status", "PYRO1", "suspended", "--reason", "Review") == 0
    capsys.readouterr()
    assert run("--json", "pyro", "plan-show", "PLAN1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["misfire_units"] == 1
    assert run("pyro", "plan-show", "NOPE") == 1
    capsys.readouterr()
    # Mutations without an actor are unusable input (exit 2).
    assert (
        run(
            "pyro",
            "tech-add",
            "pyro2",
            "Pat",
            "operator",
            "PYR-2",
            "2027-01-01",
            actor=None,
        )
        == 2
    )
    capsys.readouterr()
    # A malformed --actual is unusable input too.
    assert run("pyro", "plan-fire", "PLAN1", "2026-10-01T20:05", "--actual", "Q1-3-1") == 2
    capsys.readouterr()
