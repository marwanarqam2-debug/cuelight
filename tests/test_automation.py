"""Stage automation: axes, moves, inspections, certifications, log."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import automation, people
from cuelight.db import SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    people.add_person(
        conn,
        ACTOR,
        code="op1",
        name="Ollie Operator",
        email="op1@example.com",
        disciplines=("technician",),
    )
    people.add_person(
        conn,
        ACTOR,
        code="insp1",
        name="Ingrid Inspector",
        email="insp1@example.com",
        disciplines=("technician",),
    )
    automation.add_axis(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        code="rev1",
        name="Main revolve",
        kind="revolve",
        unit="degrees",
        min_position=0,
        max_position=360,
        max_speed=6,
        load_capacity_grams=5_000_000,
    )
    automation.add_axis(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        code="lift1",
        name="Stage lift",
        kind="lift",
        min_position=0,
        max_position=3000,
        max_speed=250,
        load_capacity_grams=1_000_000,
        service_interval_days=90,
    )
    return conn


def inspect(conn: sqlite3.Connection, axis: str = "REV1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "axis_code": axis,
        "inspector_code": "INSP1",
        "inspected_on": "2026-09-01",
        "result": "pass",
        "cost_cents": 25_000,
    }
    values.update(overrides)
    return automation.add_inspection(conn, ACTOR, **values)  # type: ignore[arg-type]


def certify(conn: sqlite3.Connection, axis: str = "REV1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "axis_code": axis,
        "person_code": "OP1",
        "certified_on": "2026-09-01",
        "expires_on": "2027-09-01",
    }
    values.update(overrides)
    return automation.certify_operator(conn, ACTOR, **values)  # type: ignore[arg-type]


def plot(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "production_code": "HAMLET",
        "axis_code": "REV1",
        "cue_label": "Q12",
        "cue_seconds": 600,
        "from_position": 0,
        "to_position": 180,
    }
    values.update(overrides)
    return automation.add_move(conn, ACTOR, **values)  # type: ignore[arg-type]


def approved_move(conn: sqlite3.Connection, **overrides: object) -> dict:
    move = plot(conn, operator_code="OP1", **overrides)
    automation.set_move_status(conn, ACTOR, int(move["id"]), "plotted")
    return automation.set_move_status(conn, ACTOR, int(move["id"]), "approved")


def test_axis_registration_and_validation(house: sqlite3.Connection) -> None:
    axis = automation.get_axis(house, "rev1")
    assert axis["stage_code"] == "MAIN"
    assert axis["home_position"] == 0
    assert axis["last_inspection_result"] is None
    with pytest.raises(ConflictError):
        automation.add_axis(
            house,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            code="REV1",
            name="Again",
            kind="revolve",
            min_position=0,
            max_position=10,
            max_speed=1,
            load_capacity_grams=100,
        )
    with pytest.raises(ValidationError):  # limits inverted
        automation.add_axis(
            house,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            code="wagon1",
            name="Wagon",
            kind="wagon",
            min_position=5000,
            max_position=0,
            max_speed=100,
            load_capacity_grams=100,
        )
    with pytest.raises(ValidationError):  # home outside limits
        automation.add_axis(
            house,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            code="wagon1",
            name="Wagon",
            kind="wagon",
            min_position=0,
            max_position=5000,
            home_position=6000,
            max_speed=100,
            load_capacity_grams=100,
        )
    with pytest.raises(NotFoundError):
        automation.get_axis(house, "nope")
    listed = automation.list_axes(house, venue_code="GRAND", stage_code="MAIN")
    assert [a["code"] for a in listed] == ["LIFT1", "REV1"]
    assert [a["code"] for a in automation.list_axes(house, kind="lift")] == ["LIFT1"]


def test_move_limits_speed_and_load(house: sqlite3.Connection) -> None:
    move = plot(house)
    assert move["distance"] == 180
    assert move["duration_seconds"] == 30  # 180 degrees at 6/s, fastest legal
    assert move["ends_seconds"] == 630
    with pytest.raises(ValidationError):  # faster than the axis may travel
        plot(house, cue_label="Q13", cue_seconds=900, duration_seconds=29)
    slower = plot(
        house,
        cue_label="Q13",
        cue_seconds=900,
        from_position=180,
        to_position=270,
        duration_seconds=60,
    )
    assert slower["duration_seconds"] == 60
    with pytest.raises(ValidationError):  # outside travel limits
        plot(house, cue_label="Q14", cue_seconds=1200, to_position=361)
    with pytest.raises(ValidationError):  # no travel
        plot(
            house,
            cue_label="Q14",
            cue_seconds=1200,
            from_position=90,
            to_position=90,
        )
    with pytest.raises(ValidationError):  # overloaded
        plot(
            house,
            cue_label="Q14",
            cue_seconds=1200,
            from_position=270,
            to_position=360,
            load_grams=5_000_001,
        )
    at_capacity = plot(
        house,
        cue_label="Q14",
        cue_seconds=1200,
        from_position=270,
        to_position=360,
        load_grams=5_000_000,
    )
    assert at_capacity["load_grams"] == 5_000_000


def test_move_overlap_back_to_back_and_cut(house: sqlite3.Connection) -> None:
    plot(house)  # 600s..630s on REV1
    with pytest.raises(ConflictError):  # same axis, overlapping window
        plot(house, cue_label="Q12A", cue_seconds=620, from_position=180, to_position=90)
    lift = plot(
        house,
        axis_code="LIFT1",
        cue_label="Q12",
        cue_seconds=610,
        from_position=0,
        to_position=1000,
    )
    assert lift["duration_seconds"] == 4  # 1000mm at 250mm/s
    back_to_back = plot(house, cue_label="Q13", cue_seconds=630, from_position=180, to_position=360)
    automation.set_move_status(house, ACTOR, int(back_to_back["id"]), "cut")
    replotted = plot(house, cue_label="Q13B", cue_seconds=630, from_position=180, to_position=270)
    assert replotted["status"] == "draft"


def test_move_state_machine_and_approval_gates(house: sqlite3.Connection) -> None:
    move = plot(house)
    with pytest.raises(StateError):  # draft cannot jump to approved
        automation.set_move_status(house, ACTOR, int(move["id"]), "approved")
    automation.set_move_status(house, ACTOR, int(move["id"]), "plotted")
    with pytest.raises(StateError):  # no operator assigned
        automation.set_move_status(house, ACTOR, int(move["id"]), "approved")
    with pytest.raises(StateError):  # operator holds no certification
        automation.assign_operator(house, ACTOR, int(move["id"]), "OP1")
    certify(house)
    assigned = automation.assign_operator(house, ACTOR, int(move["id"]), "OP1")
    assert assigned["operator_code"] == "OP1"
    approved = automation.set_move_status(house, ACTOR, int(move["id"]), "approved")
    assert approved["status"] == "approved"
    with pytest.raises(StateError):  # approved is settled but for cutting
        automation.set_move_status(house, ACTOR, int(move["id"]), "draft")
    with pytest.raises(StateError):
        automation.assign_operator(house, ACTOR, int(move["id"]), "OP1")


def test_inspection_fail_grounds_and_pass_restores(house: sqlite3.Connection) -> None:
    certify(house)
    move = plot(house, operator_code="OP1")
    automation.set_move_status(house, ACTOR, int(move["id"]), "plotted")
    with pytest.raises(ValidationError):  # a fail needs a written note
        inspect(house, result="fail")
    failed = inspect(house, result="fail", notes="Brake slip under load", cost_cents=10_000)
    assert failed["expires_on"] is None
    assert automation.get_axis(house, "REV1")["status"] == "maintenance"
    with pytest.raises(StateError):  # grounded axis takes no approvals
        automation.set_move_status(house, ACTOR, int(move["id"]), "approved")
    with pytest.raises(ValidationError):  # inspections in date order
        inspect(house, inspected_on="2026-08-01")
    passed = inspect(house, inspected_on="2026-09-10")
    assert passed["expires_on"] == "2027-03-09"  # 180-day service interval
    assert automation.get_axis(house, "REV1")["status"] == "active"
    assert automation.set_move_status(house, ACTOR, int(move["id"]), "approved")
    with pytest.raises(ValidationError):  # advisory needs a note too
        inspect(house, inspected_on="2026-09-15", result="advisory")
    advisory = inspect(
        house,
        inspected_on="2026-09-15",
        result="advisory",
        notes="Monitor gearbox noise",
    )
    assert advisory["expires_on"] == "2027-03-14"


def test_certification_overlap_and_revocation(house: sqlite3.Connection) -> None:
    first = certify(house)
    with pytest.raises(ConflictError):  # overlapping live certification
        certify(house, certified_on="2027-01-01", expires_on="2028-01-01")
    with pytest.raises(ValidationError):  # expiry before certification
        certify(
            house,
            axis="LIFT1",
            certified_on="2026-09-01",
            expires_on="2026-09-01",
        )
    revoked = automation.revoke_certification(
        house, ACTOR, int(first["id"]), revoked_on="2026-12-01"
    )
    assert revoked["revoked_on"] == "2026-12-01"
    with pytest.raises(StateError):  # already revoked
        automation.revoke_certification(house, ACTOR, int(first["id"]), revoked_on="2026-12-02")
    renewed = certify(house, certified_on="2026-12-05", expires_on="2027-12-05")
    assert renewed["revoked_on"] is None
    assert len(automation.list_certifications(house, person_code="OP1")) == 2


def test_execution_log_and_fault_grounds_axis(house: sqlite3.Connection) -> None:
    inspect(house)
    certify(house)
    first = approved_move(house)
    second = approved_move(
        house, cue_label="Q20", cue_seconds=1800, from_position=180, to_position=360
    )
    performance_id = add_performance(house)
    ran = automation.log_execution(
        house,
        ACTOR,
        move_id=int(first["id"]),
        performance_id=performance_id,
        executed_at="2026-10-01T19:40",
        outcome="completed",
    )
    assert ran["actual_duration_seconds"] == 30  # planned duration by default
    assert ran["operator_code"] == "OP1"
    with pytest.raises(ConflictError):  # logged once per performance
        automation.log_execution(
            house,
            ACTOR,
            move_id=int(first["id"]),
            performance_id=performance_id,
            executed_at="2026-10-01T19:41",
            outcome="completed",
        )
    with pytest.raises(ValidationError):  # a fault needs a note
        automation.log_execution(
            house,
            ACTOR,
            move_id=int(second["id"]),
            performance_id=performance_id,
            executed_at="2026-10-01T20:00",
            outcome="faulted",
        )
    faulted = automation.log_execution(
        house,
        ACTOR,
        move_id=int(second["id"]),
        performance_id=performance_id,
        executed_at="2026-10-01T20:00",
        outcome="faulted",
        actual_duration_seconds=12,
        repair_cost_cents=12_345,
        notes="Drive tripped at 300 degrees",
    )
    assert faulted["repair_cost_cents"] == 12_345
    axis = automation.get_axis(house, "REV1")
    assert axis["status"] == "maintenance"
    assert axis["fault_count"] == 1
    third = plot(
        house,
        cue_label="Q30",
        cue_seconds=3000,
        from_position=360,
        to_position=180,
        operator_code="OP1",
    )
    automation.set_move_status(house, ACTOR, int(third["id"]), "plotted")
    with pytest.raises(StateError):  # grounded until it passes inspection
        automation.set_move_status(house, ACTOR, int(third["id"]), "approved")
    log = automation.list_executions(house, performance_id=performance_id)
    assert [e["outcome"] for e in log] == ["completed", "faulted"]


def test_execution_gates_certification_and_inspection(
    house: sqlite3.Connection,
) -> None:
    # LIFT1: inspected long ago on a 90-day interval, so expired by
    # the performance; OP1 certified only until before the show.
    inspect(house, axis="LIFT1", inspected_on="2026-01-01")
    certify(house, axis="LIFT1", certified_on="2026-01-01", expires_on="2026-09-30")
    move = approved_move(
        house,
        axis_code="LIFT1",
        cue_label="Q5",
        cue_seconds=300,
        from_position=0,
        to_position=1000,
    )
    performance_id = add_performance(house)
    with pytest.raises(StateError):  # inspection expired 2022-04-01
        automation.log_execution(
            house,
            ACTOR,
            move_id=int(move["id"]),
            performance_id=performance_id,
            executed_at="2026-10-01T19:35",
            outcome="completed",
        )
    report = automation.readiness_report(house, performance_id)
    assert report["ready"] is False
    assert any("inspection expired" in b for b in report["blockers"])
    assert any("not certified" in b for b in report["blockers"])
    # A fresh pass clears the inspection gate; the lapsed
    # certification still refuses the run.
    inspect(house, axis="LIFT1", inspected_on="2026-09-15")
    with pytest.raises(StateError):
        automation.log_execution(
            house,
            ACTOR,
            move_id=int(move["id"]),
            performance_id=performance_id,
            executed_at="2026-10-01T19:35",
            outcome="completed",
        )


def test_readiness_ready_and_blockers(house: sqlite3.Connection) -> None:
    inspect(house)
    certify(house)
    approved_move(house)
    approved_move(house, cue_label="Q20", cue_seconds=1800, from_position=180, to_position=360)
    performance_id = add_performance(house)
    report = automation.readiness_report(house, performance_id)
    assert report["ready"] is True
    assert report["approved_moves"] == 2
    assert report["blockers"] == []

    draft = plot(house, cue_label="Q40", cue_seconds=4000, from_position=360, to_position=180)
    report = automation.readiness_report(house, performance_id)
    assert report["ready"] is False
    assert any(f"move #{draft['id']}" in b and "draft" in b for b in report["blockers"])
    automation.set_move_status(house, ACTOR, int(draft["id"]), "cut")

    # A plot that does not start where the machine will be.
    inspect(house, axis="LIFT1")
    certify(house, axis="LIFT1")
    approved_move(
        house,
        axis_code="LIFT1",
        cue_label="Q6",
        cue_seconds=700,
        from_position=500,
        to_position=1500,
    )
    report = automation.readiness_report(house, performance_id)
    assert any("will be at 0" in b for b in report["blockers"])


def test_axis_status_rules(house: sqlite3.Connection) -> None:
    certify(house)
    plot(house, operator_code="OP1")
    with pytest.raises(StateError):  # live moves block retirement
        automation.set_axis_status(house, ACTOR, "REV1", "retired")
    with pytest.raises(StateError):  # already active
        automation.set_axis_status(house, ACTOR, "REV1", "active")
    automation.set_axis_status(house, ACTOR, "REV1", "maintenance")
    with pytest.raises(ValidationError):  # return to service needs a date
        automation.set_axis_status(house, ACTOR, "REV1", "active")
    with pytest.raises(StateError):  # never inspected
        automation.set_axis_status(house, ACTOR, "REV1", "active", on="2026-09-02")
    inspect(house)
    assert automation.get_axis(house, "REV1")["status"] == "active"
    retired = automation.set_axis_status(house, ACTOR, "LIFT1", "retired")
    assert retired["status"] == "retired"
    with pytest.raises(StateError):  # retired is terminal
        automation.set_axis_status(house, ACTOR, "LIFT1", "active", on="2026-09-02")
    with pytest.raises(StateError):  # and takes no moves
        plot(
            house,
            axis_code="LIFT1",
            cue_label="Q1",
            cue_seconds=60,
            from_position=0,
            to_position=500,
        )


def test_utilisation_and_overdue_reports(house: sqlite3.Connection) -> None:
    inspect(house)  # REV1 pass, $250.00, expires 2027-02-28
    certify(house)
    first = approved_move(house)
    second = approved_move(
        house, cue_label="Q20", cue_seconds=1800, from_position=180, to_position=360
    )
    performance_id = add_performance(house)
    automation.log_execution(
        house,
        ACTOR,
        move_id=int(first["id"]),
        performance_id=performance_id,
        executed_at="2026-10-01T19:40",
        outcome="completed",
    )
    automation.log_execution(
        house,
        ACTOR,
        move_id=int(second["id"]),
        performance_id=performance_id,
        executed_at="2026-10-01T20:00",
        outcome="faulted",
        repair_cost_cents=12_345,
        notes="Drive tripped",
    )
    rows = {row["axis_code"]: row for row in automation.utilisation_report(house)}
    rev = rows["REV1"]
    assert rev["plotted_moves"] == 2
    assert rev["planned_seconds"] == 60
    assert rev["executions"] == 2
    assert rev["faulted"] == 1
    assert rev["fault_rate_pct"] == 50.0
    assert rev["travel_units"] == 180  # only the completed move travelled
    assert rev["inspection_cost_cents"] == 25_000
    assert rev["repair_cost_cents"] == 12_345
    assert rev["total_cost_cents"] == 37_345
    assert rows["LIFT1"]["fault_rate_pct"] is None

    overdue = automation.overdue_inspections_report(house, on="2026-10-01")
    assert [row["axis_code"] for row in overdue] == ["LIFT1"]  # never inspected
    assert overdue[0]["days_overdue"] is None
    overdue = automation.overdue_inspections_report(house, on="2027-03-30")
    by_code = {row["axis_code"]: row for row in overdue}
    assert by_code["REV1"]["expires_on"] == "2027-02-28"
    assert by_code["REV1"]["days_overdue"] == 30


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("init") == 0
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "grand", "main", "Main House") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("production", "status", "hamlet", "approved") == 0
    assert run("person", "add", "op1", "Ollie Operator", "op1@example.com") == 0
    assert run("person", "add", "insp1", "Ingrid Inspector", "insp1@example.com") == 0
    assert (
        run(
            "automation",
            "axis-add",
            "grand",
            "main",
            "rev1",
            "Main revolve",
            "revolve",
            "--unit",
            "degrees",
            "--min",
            "0",
            "--max",
            "360",
            "--max-speed",
            "6",
            "--capacity-grams",
            "5000000",
        )
        == 0
    )
    assert (
        run(
            "automation",
            "inspection-add",
            "REV1",
            "insp1",
            "2026-09-01",
            "pass",
            "--cost",
            "250.00",
        )
        == 0
    )
    assert run("automation", "certify", "REV1", "op1", "2026-09-01", "2027-09-01") == 0
    assert (
        run(
            "automation",
            "move-add",
            "hamlet",
            "REV1",
            "Q12",
            "600",
            "0",
            "180",
            "--operator",
            "op1",
        )
        == 0
    )
    assert run("automation", "move-status", "1", "plotted") == 0
    assert run("automation", "move-status", "1", "approved") == 0
    assert run("performance", "add", "hamlet", "grand", "main", "2026-10-01T19:30") == 0
    assert run("automation", "readiness", "1") == 0
    assert "READY" in capsys.readouterr().out
    assert run("automation", "execute", "1", "1", "2026-10-01T19:40", "completed") == 0
    assert run("automation", "axis-list") == 0
    assert run("automation", "axis-show", "REV1") == 0
    assert run("automation", "inspection-list") == 0
    assert run("automation", "certification-list") == 0
    assert run("automation", "move-list", "--production", "hamlet") == 0
    assert run("automation", "move-show", "1") == 0
    assert run("automation", "execution-list", "--performance", "1") == 0
    assert run("automation", "utilisation") == 0
    assert run("automation", "overdue", "2026-10-01") == 0


def test_extra_gates_and_filters(house: sqlite3.Connection) -> None:
    from cuelight import boxoffice, productions, venues

    inspect(house)
    inspect(house, axis="LIFT1", result="fail", notes="Hydraulic leak")
    assert [i["axis_code"] for i in automation.list_inspections(house, result="fail")] == ["LIFT1"]
    assert len(automation.list_inspections(house, axis_code="REV1")) == 1
    overdue = automation.overdue_inspections_report(house, on="2026-09-02")
    assert [row["axis_code"] for row in overdue] == ["LIFT1"]
    assert "failed" in overdue[0]["reason"]
    assert [a["code"] for a in automation.list_axes(house, venue_code="GRAND")] == [
        "LIFT1",
        "REV1",
    ]
    assert [a["code"] for a in automation.list_axes(house, status="maintenance")] == ["LIFT1"]
    with pytest.raises(ValidationError):  # stage filter needs its venue
        automation.list_axes(house, stage_code="MAIN")

    certify(house)
    move = approved_move(house)
    assert [m["id"] for m in automation.list_moves(house, axis_code="REV1")] == [move["id"]]
    assert automation.list_moves(house, status="draft") == []
    performance_id = add_performance(house)
    with pytest.raises(ValidationError):  # repair money needs a fault
        automation.log_execution(
            house,
            ACTOR,
            move_id=int(move["id"]),
            performance_id=performance_id,
            executed_at="2026-10-01T19:40",
            outcome="completed",
            repair_cost_cents=100,
        )
    skipped = automation.log_execution(
        house,
        ACTOR,
        move_id=int(move["id"]),
        performance_id=performance_id,
        executed_at="2026-10-01T19:40",
        outcome="skipped",
        notes="Held for a latecomer scene change",
    )
    assert skipped["actual_duration_seconds"] is None
    assert len(automation.list_executions(house, outcome="skipped")) == 1
    assert len(automation.list_executions(house, move_id=int(move["id"]))) == 1

    # A move cannot run against another production's performance.
    productions.add_production(house, ACTOR, code="macbeth", title="Macbeth")
    productions.set_production_status(house, ACTOR, "MACBETH", "approved")
    other = boxoffice.add_performance(
        house,
        ACTOR,
        production_code="MACBETH",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-02T19:30",
    )
    second = approved_move(
        house, cue_label="Q20", cue_seconds=1800, from_position=180, to_position=360
    )
    with pytest.raises(ValidationError):
        automation.log_execution(
            house,
            ACTOR,
            move_id=int(second["id"]),
            performance_id=int(other["id"]),
            executed_at="2026-10-02T19:40",
            outcome="completed",
        )
    empty = automation.readiness_report(house, int(other["id"]))
    assert empty["ready"] is False
    assert "no automation moves" in empty["blockers"][0]

    # An axis fixed to another stage than the production plays on.
    venues.add_venue(house, ACTOR, code="studio", name="Studio")
    venues.add_stage(house, ACTOR, venue_code="STUDIO", code="box", name="Black Box")
    productions.assign_stage(house, ACTOR, "HAMLET", venue_code="STUDIO", stage_code="BOX")
    with pytest.raises(ConflictError):
        plot(house, cue_label="Q50", cue_seconds=5000, from_position=360, to_position=180)


def test_schema_version(house: sqlite3.Connection) -> None:
    assert current_version(house) == SCHEMA_VERSION >= 49
