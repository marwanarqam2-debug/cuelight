"""CLI commands for drone and aerial light-show operations."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import drones
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def register(subparsers: Any) -> None:
    """Register the ``drones`` command group."""
    group = add_group(subparsers, "drones", "Drone and aerial light-show operations")

    unit = add_command(group, "unit-add", "Register an aircraft", _unit_add)
    unit.add_argument("code")
    unit.add_argument("name")
    unit.add_argument("serial")
    unit.add_argument("aircraft_class", choices=drones.AIRCRAFT_CLASSES)
    unit.add_argument("max_takeoff_weight_g", type=int)
    unit.add_argument("max_speed_kmh", type=int)
    unit.add_argument("max_altitude_m", type=int)
    unit.add_argument("--purchase-cost", default="0")
    unit.add_argument("--notes", default="")

    units = add_command(group, "units", "List aircraft", _unit_list)
    units.add_argument("--status", choices=drones.UNIT_STATUSES)
    units.add_argument("--aircraft-class", choices=drones.AIRCRAFT_CLASSES)

    unit_show = add_command(group, "unit-show", "Show one aircraft", _unit_show)
    unit_show.add_argument("code")

    unit_retire = add_command(group, "unit-retire", "Retire an aircraft", _unit_retire)
    unit_retire.add_argument("code")

    pilot = add_command(group, "pilot-add", "Licence a pilot", _pilot_add)
    pilot.add_argument("code")
    pilot.add_argument("person")
    pilot.add_argument("licence_class", choices=drones.LICENCE_CLASSES)
    pilot.add_argument("certified_on")
    pilot.add_argument("expires_on")
    pilot.add_argument("--licence-number", default="")
    pilot.add_argument("--notes", default="")

    pilots = add_command(group, "pilots", "List pilot licences", _pilot_list)
    pilots.add_argument("--person")
    pilots.add_argument("--licence-class", choices=drones.LICENCE_CLASSES)
    pilots.add_argument("--status", choices=drones.PILOT_STATUSES)

    pilot_show = add_command(group, "pilot-show", "Show one pilot licence", _pilot_show)
    pilot_show.add_argument("code")

    suspend = add_command(group, "pilot-suspend", "Suspend a licence", _pilot_suspend)
    suspend.add_argument("code")

    reactivate = add_command(group, "pilot-reactivate", "Reactivate a licence", _pilot_reactivate)
    reactivate.add_argument("code")
    reactivate.add_argument("as_of")

    battery = add_command(group, "battery-add", "Register a battery pack", _battery_add)
    battery.add_argument("code")
    battery.add_argument("serial")
    battery.add_argument("--cycles", type=int, default=0)
    battery.add_argument("--health-pct", type=int, default=100)
    battery.add_argument("--charge-pct", type=int, default=100)
    battery.add_argument("--purchase-cost", default="0")
    battery.add_argument("--notes", default="")

    batteries = add_command(group, "batteries", "List battery packs", _battery_list)
    batteries.add_argument("--status", choices=drones.BATTERY_STATUSES)

    battery_show = add_command(group, "battery-show", "Show one battery pack", _battery_show)
    battery_show.add_argument("code")

    battery_charge = add_command(group, "battery-charge", "Charge a pack", _battery_charge)
    battery_charge.add_argument("code")
    battery_charge.add_argument("charge_pct", type=int)

    battery_quarantine = add_command(
        group, "battery-quarantine", "Quarantine a pack", _battery_quarantine
    )
    battery_quarantine.add_argument("code")

    battery_retire = add_command(group, "battery-retire", "Retire a pack", _battery_retire)
    battery_retire.add_argument("code")

    show = add_command(group, "show-add", "Open a drone show", _show_add)
    show.add_argument("code")
    show.add_argument("production")
    show.add_argument("title")
    show.add_argument("--pic")
    show.add_argument("--notes", default="")

    shows = add_command(group, "shows", "List drone shows", _show_list)
    shows.add_argument("--production")
    shows.add_argument("--status", choices=drones.SHOW_STATUSES)

    show_show = add_command(group, "show-show", "Show one drone show", _show_show)
    show_show.add_argument("code")

    show_pic = add_command(group, "show-pic", "Name the show's PIC", _show_pic)
    show_pic.add_argument("code")
    show_pic.add_argument("person")
    show_pic.add_argument("--as-of")

    assess = add_command(group, "show-assess", "Risk-assess a show", _show_assess)
    assess.add_argument("code")
    assess.add_argument("as_of")

    approve = add_command(group, "show-approve", "Approve a show (gate)", _show_approve)
    approve.add_argument("code")
    approve.add_argument("as_of")
    approve.add_argument("--approver")

    flown = add_command(group, "show-flown", "Mark a show flown", _show_flown)
    flown.add_argument("code")
    flown.add_argument("flown_on")

    show_retire = add_command(group, "show-retire", "Retire a show", _show_retire)
    show_retire.add_argument("code")

    zone = add_command(group, "zone-add", "Add a geofence zone", _zone_add)
    zone.add_argument("code")
    zone.add_argument("show")
    zone.add_argument("name")
    zone.add_argument("kind", choices=drones.ZONE_KINDS)
    zone.add_argument("max_altitude_m", type=int)
    zone.add_argument("--min-audience-distance-m", type=int, default=0)
    zone.add_argument("--notes", default="")

    zones = add_command(group, "zones", "List geofence zones", _zone_list)
    zones.add_argument("--show")
    zones.add_argument("--kind", choices=drones.ZONE_KINDS)

    sortie = add_command(group, "sortie-add", "Add a sortie to a show", _sortie_add)
    sortie.add_argument("show")
    sortie.add_argument("unit")
    sortie.add_argument("battery")
    sortie.add_argument("zone")
    sortie.add_argument("sequence", type=int)
    sortie.add_argument("description")
    sortie.add_argument("effect", choices=drones.SORTIE_EFFECTS)
    sortie.add_argument("altitude_m", type=int)
    sortie.add_argument("speed_kmh", type=int)
    sortie.add_argument("duration_minutes", type=int)
    sortie.add_argument("audience_distance_m", type=int)
    sortie.add_argument("--notes", default="")

    sorties = add_command(group, "sorties", "List sorties", _sortie_list)
    sorties.add_argument("--show")
    sorties.add_argument("--unit")
    sorties.add_argument("--battery")
    sorties.add_argument("--status", choices=drones.SORTIE_STATUSES)

    sortie_cancel = add_command(group, "sortie-cancel", "Cancel a sortie", _sortie_cancel)
    sortie_cancel.add_argument("show")
    sortie_cancel.add_argument("sequence", type=int)

    sortie_complete = add_command(group, "sortie-complete", "Log a sortie flown", _sortie_complete)
    sortie_complete.add_argument("show")
    sortie_complete.add_argument("sequence", type=int)
    sortie_complete.add_argument("flown_on")
    sortie_complete.add_argument("--actual-minutes", type=int)
    sortie_complete.add_argument("--battery-drain-pct", type=int)

    weather = add_command(group, "weather-add", "Record weather", _weather_add)
    weather.add_argument("code")
    weather.add_argument("show")
    weather.add_argument("recorded_at")
    weather.add_argument("recorded_by")
    weather.add_argument("wind_kmh", type=int)
    weather.add_argument("gust_kmh", type=int)
    weather.add_argument("visibility_m", type=int)
    weather.add_argument("--performance", type=int)
    weather.add_argument("--temperature-c", type=int)
    weather.add_argument("--notes", default="")

    weather_list = add_command(group, "weather", "List weather records", _weather_list)
    weather_list.add_argument("--show")
    weather_list.add_argument("--performance", type=int)

    check = add_command(group, "check-add", "Record a pre-flight check", _check_add)
    check.add_argument("code")
    check.add_argument("show")
    check.add_argument("kind", choices=drones.CHECK_KINDS)
    check.add_argument("result", choices=drones.CHECK_RESULTS)
    check.add_argument("checked_at")
    check.add_argument("checked_by")
    check.add_argument("--performance", type=int)
    check.add_argument("--notes", default="")

    checks = add_command(group, "checks", "List pre-flight checks", _check_list)
    checks.add_argument("--show")
    checks.add_argument("--performance", type=int)
    checks.add_argument("--kind", choices=drones.CHECK_KINDS)
    checks.add_argument("--result", choices=drones.CHECK_RESULTS)

    incident = add_command(group, "incident-add", "Report an incident", _incident_add)
    incident.add_argument("code")
    incident.add_argument("reported_by")
    incident.add_argument("severity", choices=drones.INCIDENT_SEVERITIES)
    incident.add_argument("description")
    incident.add_argument("--show")
    incident.add_argument("--unit")
    incident.add_argument("--notes", default="")

    incidents = add_command(group, "incidents", "List incidents", _incident_list)
    incidents.add_argument("--show")
    incidents.add_argument("--unit")
    incidents.add_argument("--status", choices=drones.INCIDENT_STATUSES)
    incidents.add_argument("--severity", choices=drones.INCIDENT_SEVERITIES)

    review = add_command(
        group, "incident-review", "Move an incident under review", _incident_review
    )
    review.add_argument("code")

    resolve = add_command(group, "incident-resolve", "Resolve an incident", _incident_resolve)
    resolve.add_argument("code")
    resolve.add_argument("resolution")
    resolve.add_argument("--resolved-by")

    maintenance = add_command(group, "maintenance-add", "Schedule maintenance", _maintenance_add)
    maintenance.add_argument("code")
    maintenance.add_argument("unit")
    maintenance.add_argument("kind", choices=drones.MAINTENANCE_KINDS)
    maintenance.add_argument("scheduled_on")
    maintenance.add_argument("--cost", default="0")
    maintenance.add_argument("--technician", default="")
    maintenance.add_argument("--notes", default="")

    maintenance_list = add_command(group, "maintenance", "List maintenance", _maintenance_list)
    maintenance_list.add_argument("--unit")
    maintenance_list.add_argument("--status", choices=drones.MAINTENANCE_STATUSES)
    maintenance_list.add_argument("--kind", choices=drones.MAINTENANCE_KINDS)

    maintenance_start = add_command(
        group, "maintenance-start", "Start maintenance", _maintenance_start
    )
    maintenance_start.add_argument("code")

    maintenance_complete = add_command(
        group, "maintenance-complete", "Complete maintenance", _maintenance_complete
    )
    maintenance_complete.add_argument("code")
    maintenance_complete.add_argument("completed_on")
    maintenance_complete.add_argument("--cost")

    maintenance_cancel = add_command(
        group, "maintenance-cancel", "Cancel maintenance", _maintenance_cancel
    )
    maintenance_cancel.add_argument("code")

    hire = add_command(group, "hire-add", "Book a unit hire", _hire_add)
    hire.add_argument("code")
    hire.add_argument("unit")
    hire.add_argument("hirer")
    hire.add_argument("starts_on")
    hire.add_argument("ends_on")
    hire.add_argument("--fee", default="0")
    hire.add_argument("--deposit", default="0")
    hire.add_argument("--condition-out", choices=drones.HIRE_CONDITIONS, default="good")
    hire.add_argument("--notes", default="")

    hires = add_command(group, "hires", "List hires", _hire_list)
    hires.add_argument("--unit")
    hires.add_argument("--status", choices=drones.HIRE_STATUSES)

    hire_out = add_command(group, "hire-out", "Send a hire out", _hire_out)
    hire_out.add_argument("code")

    hire_return = add_command(group, "hire-return", "Take a hire back", _hire_return)
    hire_return.add_argument("code")
    hire_return.add_argument("condition_in", choices=drones.HIRE_CONDITIONS)
    hire_return.add_argument("returned_on")

    hire_cancel = add_command(group, "hire-cancel", "Cancel a hire", _hire_cancel)
    hire_cancel.add_argument("code")

    readiness = add_command(group, "readiness", "Approval gate for one show", _readiness)
    readiness.add_argument("show")
    readiness.add_argument("as_of")

    performance = add_command(
        group,
        "performance-readiness",
        "Readiness for one performance",
        _performance_readiness,
    )
    performance.add_argument("show")
    performance.add_argument("performance", type=int)

    inspection = add_command(
        group, "inspection-report", "Inspection/calibration report", _inspection_report
    )
    inspection.add_argument("as_of")
    inspection.add_argument("--within-days", type=int, default=30)

    add_command(group, "battery-report", "Battery fleet report", _battery_report)

    add_command(group, "flight-report", "Flight-time totals", _flight_report)

    digest = add_command(group, "digest", "Drones digest", _digest)
    digest.add_argument("as_of")


def _hours(flight_hours_x10: int) -> str:
    return f"{flight_hours_x10 / 10:.1f} h"


def _unit_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(
        rows, {"purchase_cost_cents": "cost", "maintenance_cost_cents": "maint_cost"}
    )
    for row in shown:
        row["flight_hours"] = _hours(int(row["flight_hours_x10"]))
    return table(
        shown,
        [
            ("code", "Unit"),
            ("name", "Name"),
            ("serial", "Serial"),
            ("aircraft_class", "Class"),
            ("max_takeoff_weight_g", "MTOW g"),
            ("max_speed_kmh", "Max km/h"),
            ("max_altitude_m", "Max m"),
            ("flight_hours", "Flown"),
            ("cost", "Cost"),
            ("maint_cost", "Maint spend"),
            ("inspection_due_on", "Insp due"),
            ("open_incident_count", "Open inc"),
            ("status", "Status"),
        ],
    )


def _unit_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.add_unit(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        serial=args.serial,
        aircraft_class=args.aircraft_class,
        max_takeoff_weight_g=args.max_takeoff_weight_g,
        max_speed_kmh=args.max_speed_kmh,
        max_altitude_m=args.max_altitude_m,
        purchase_cost_cents=parse_cents(args.purchase_cost, "purchase_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Drone unit {data['code']} ({data['name']}, {data['aircraft_class']},"
        f" serial {data['serial']}) registered active.",
    )


def _unit_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = drones.list_units(ctx.conn, status=args.status, aircraft_class=args.aircraft_class)
    return Result(rows, _unit_table(rows))


def _unit_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.get_unit(ctx.conn, args.code)
    by_kind = ", ".join(
        f"{kind} {format_cents(int(cents))}"
        for kind, cents in data["maintenance_by_kind_cents"].items()
        if cents
    )
    lines = [
        _unit_table([data]),
        f"Flight time {data['flight_minutes']} min ({_hours(int(data['flight_hours_x10']))})"
        f" over {data['flown_sortie_count']} flown sortie(s);"
        f" maintenance spend {format_cents(int(data['maintenance_cost_cents']))}"
        + (f" ({by_kind})" if by_kind else "")
        + f"; last inspection {data['last_inspection_on'] or 'never'}"
        + f", due {data['inspection_due_on'] or '-'}"
        + f"; {data['open_incident_count']} open incident(s).",
    ]
    return Result(data, "\n".join(lines))


def _unit_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.retire_unit(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Drone unit {data['code']} retired.")


def _pilot_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["flight_hours"] = _hours(int(row["flight_hours_x10"]))
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Licence"),
            ("person_code", "Person"),
            ("person_name", "Name"),
            ("licence_class", "Class"),
            ("licence_number", "Number"),
            ("certified_on", "Certified"),
            ("expires_on", "Expires"),
            ("flight_hours", "Flown"),
            ("status", "Status"),
        ],
    )


def _pilot_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.add_pilot(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        person_code=args.person,
        licence_class=args.licence_class,
        certified_on=args.certified_on,
        expires_on=args.expires_on,
        licence_number=args.licence_number,
        notes=args.notes,
    )
    return Result(
        data,
        f"{data['person_code']} licensed {data['licence_class']} ({data['code']})"
        f" until {data['expires_on']}.",
    )


def _pilot_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = drones.list_pilots(
        ctx.conn,
        person_code=args.person,
        licence_class=args.licence_class,
        status=args.status,
    )
    return Result(rows, _pilot_table(rows))


def _pilot_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.get_pilot(ctx.conn, args.code)
    lines = [
        _pilot_table([data]),
        f"PIC of {data['pic_show_count']} show(s);"
        f" flight time {data['flight_minutes']} min"
        f" ({_hours(int(data['flight_hours_x10']))}).",
    ]
    return Result(data, "\n".join(lines))


def _pilot_suspend(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.suspend_pilot(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Licence {data['code']} suspended.")


def _pilot_reactivate(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.reactivate_pilot(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Licence {data['code']} active again.")


def _battery_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"purchase_cost_cents": "cost"}),
        [
            ("code", "Battery"),
            ("serial", "Serial"),
            ("cycles", "Cycles"),
            ("health_pct", "Health %"),
            ("charge_pct", "Charge %"),
            ("usable", "Usable"),
            ("retirement_due", "Retire due"),
            ("planned_sortie_count", "Planned"),
            ("cost", "Cost"),
            ("status", "Status"),
        ],
    )


def _battery_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.add_battery(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        serial=args.serial,
        cycles=args.cycles,
        health_pct=args.health_pct,
        charge_pct=args.charge_pct,
        purchase_cost_cents=parse_cents(args.purchase_cost, "purchase_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Battery {data['code']} (serial {data['serial']}) registered {data['status']}"
        f" at {data['charge_pct']}% charge, {data['health_pct']}% health.",
    )


def _battery_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = drones.list_batteries(ctx.conn, status=args.status)
    return Result(rows, _battery_table(rows))


def _battery_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.get_battery(ctx.conn, args.code)
    return Result(data, _battery_table([data]))


def _battery_charge(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.charge_battery(
        ctx.conn, ctx.require_actor(), args.code, charge_pct=args.charge_pct
    )
    return Result(data, f"Battery {data['code']} charged to {data['charge_pct']}%, available.")


def _battery_quarantine(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.quarantine_battery(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Battery {data['code']} quarantined.")


def _battery_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.retire_battery(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Battery {data['code']} retired.")


def _show_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Show"),
            ("title", "Title"),
            ("production_code", "Production"),
            ("pic_code", "PIC"),
            ("sortie_count", "Sorties"),
            ("zone_count", "Zones"),
            ("planned_minutes", "Planned min"),
            ("flown_minutes", "Flown min"),
            ("open_incident_count", "Open inc"),
            ("approved_by", "Approved by"),
            ("status", "Status"),
        ],
    )


def _sortie_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("show_code", "Show"),
            ("sequence", "Seq"),
            ("unit_code", "Unit"),
            ("unit_class", "Class"),
            ("battery_code", "Battery"),
            ("zone_code", "Zone"),
            ("description", "Description"),
            ("effect", "Effect"),
            ("altitude_m", "Alt m"),
            ("altitude_cap_m", "Cap m"),
            ("speed_kmh", "km/h"),
            ("duration_minutes", "Min"),
            ("audience_distance_m", "Aud m"),
            ("estimated_consumption_pct", "Est %"),
            ("status", "Status"),
        ],
    )


def _zone_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Zone"),
            ("show_code", "Show"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("max_altitude_m", "Max alt m"),
            ("min_audience_distance_m", "Min aud m"),
        ],
    )


def _show_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.add_show(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        title=args.title,
        pic_code=args.pic,
        notes=args.notes,
    )
    return Result(
        data,
        f"Drone show {data['code']} ({data['title']}) opened in draft"
        f" for {data['production_code']}.",
    )


def _show_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = drones.list_shows(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _show_table(rows))


def _show_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.get_show(ctx.conn, args.code)
    lines = [_show_table([data])]
    if data["sorties"]:
        lines += ["", _sortie_table(data["sorties"])]
    if data["zones"]:
        lines += ["", _zone_table(data["zones"])]
    return Result(data, "\n".join(lines))


def _show_pic(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.set_show_pic(
        ctx.conn, ctx.require_actor(), args.code, args.person, as_of=args.as_of
    )
    return Result(data, f"{data['pic_code']} is PIC of drone show {data['code']}.")


def _show_assess(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.assess_show(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Drone show {data['code']} risk assessed as of {args.as_of}.")


def _show_approve(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.approve_show(
        ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of, approver=args.approver
    )
    return Result(
        data, f"Drone show {data['code']} approved by {data['approved_by']} as of {args.as_of}."
    )


def _show_flown(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.mark_show_flown(ctx.conn, ctx.require_actor(), args.code, flown_on=args.flown_on)
    text = (
        f"Drone show {data['code']} flown on {data['flown_on']}:"
        f" {data['completed_sorties']} sortie(s) completed,"
        f" {data['flown_minutes']} flown minute(s) logged."
    )
    if data["retired_batteries"]:
        text += f" Retired batteries: {', '.join(data['retired_batteries'])}."
    return Result(data, text)


def _show_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.retire_show(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Drone show {data['code']} retired.")


def _zone_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.add_zone(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        show_code=args.show,
        name=args.name,
        kind=args.kind,
        max_altitude_m=args.max_altitude_m,
        min_audience_distance_m=args.min_audience_distance_m,
        notes=args.notes,
    )
    return Result(
        data,
        f"Zone {data['code']} ({data['kind']}) on {data['show_code']},"
        f" cap {data['max_altitude_m']} m, audience at least"
        f" {data['min_audience_distance_m']} m.",
    )


def _zone_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = drones.list_zones(ctx.conn, show_code=args.show, kind=args.kind)
    return Result(rows, _zone_table(rows))


def _sortie_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.add_sortie(
        ctx.conn,
        ctx.require_actor(),
        show_code=args.show,
        unit_code=args.unit,
        battery_code=args.battery,
        zone_code=args.zone,
        sequence=args.sequence,
        description=args.description,
        effect=args.effect,
        altitude_m=args.altitude_m,
        speed_kmh=args.speed_kmh,
        duration_minutes=args.duration_minutes,
        audience_distance_m=args.audience_distance_m,
        notes=args.notes,
    )
    return Result(
        data,
        f"Sortie {data['sequence']} on {data['show_code']}: {data['unit_code']}"
        f" {data['effect']} at {data['altitude_m']} m for"
        f" {data['duration_minutes']} min, estimated drain"
        f" {data['estimated_consumption_pct']}% of {data['battery_code']}.",
    )


def _sortie_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = drones.list_sorties(
        ctx.conn,
        show_code=args.show,
        unit_code=args.unit,
        battery_code=args.battery,
        status=args.status,
    )
    return Result(rows, _sortie_table(rows))


def _sortie_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.cancel_sortie(ctx.conn, ctx.require_actor(), args.show, args.sequence)
    return Result(data, f"Sortie {data['sequence']} of {data['show_code']} cancelled.")


def _sortie_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.complete_sortie(
        ctx.conn,
        ctx.require_actor(),
        args.show,
        args.sequence,
        flown_on=args.flown_on,
        actual_minutes=args.actual_minutes,
        battery_drain_pct=args.battery_drain_pct,
    )
    text = (
        f"Sortie {data['sequence']} of {data['show_code']} flown"
        f" {data['flown_minutes']} min on {data['flown_on']};"
        f" battery {data['battery_code']} drained {data['battery_drain_pct']}%."
    )
    if data["battery_retired"]:
        text += f" Battery {data['battery_code']} retired."
    if data["show_flown"]:
        text += f" Show {data['show_code']} has flown."
    return Result(data, text)


def _weather_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Weather"),
            ("show_code", "Show"),
            ("performance_id", "Perf"),
            ("recorded_at", "Recorded"),
            ("recorded_by", "By"),
            ("wind_kmh", "Wind"),
            ("gust_kmh", "Gust"),
            ("visibility_m", "Vis m"),
            ("temperature_c", "Temp C"),
        ],
    )


def _weather_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.add_weather(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        show_code=args.show,
        recorded_at=args.recorded_at,
        recorded_by=args.recorded_by,
        wind_kmh=args.wind_kmh,
        gust_kmh=args.gust_kmh,
        visibility_m=args.visibility_m,
        performance_id=args.performance,
        temperature_c=args.temperature_c,
        notes=args.notes,
    )
    verdict = "within limits" if data["within_limits"] else "OUTSIDE limits"
    return Result(
        data,
        f"Weather {data['code']} for {data['show_code']}: wind {data['wind_kmh']}"
        f" gusting {data['gust_kmh']} km/h, visibility {data['visibility_m']} m"
        f" -- {verdict}.",
    )


def _weather_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = drones.list_weather(ctx.conn, show_code=args.show, performance_id=args.performance)
    return Result(rows, _weather_table(rows))


def _check_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Check"),
            ("show_code", "Show"),
            ("performance_id", "Perf"),
            ("kind", "Kind"),
            ("result", "Result"),
            ("checked_at", "Checked"),
            ("checked_by", "By"),
        ],
    )


def _check_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.add_check(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        show_code=args.show,
        kind=args.kind,
        result=args.result,
        checked_at=args.checked_at,
        checked_by=args.checked_by,
        performance_id=args.performance,
        notes=args.notes,
    )
    text = f"Check {data['code']} ({data['kind']}): {data['result']}."
    if data["dropped_approval"]:
        text += f" Show {data['show_code']} dropped to risk_assessed."
    return Result(data, text)


def _check_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = drones.list_checks(
        ctx.conn,
        show_code=args.show,
        performance_id=args.performance,
        kind=args.kind,
        result=args.result,
    )
    return Result(rows, _check_table(rows))


def _incident_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Incident"),
            ("show_code", "Show"),
            ("unit_code", "Unit"),
            ("severity", "Severity"),
            ("reported_by", "Reported by"),
            ("description", "Description"),
            ("resolved_by", "Resolved by"),
            ("status", "Status"),
        ],
    )


def _incident_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.add_incident(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        reported_by=args.reported_by,
        severity=args.severity,
        description=args.description,
        show_code=args.show,
        unit_code=args.unit,
        notes=args.notes,
    )
    text = f"Incident {data['code']} ({data['severity']}) opened."
    if data["dropped_shows"]:
        text += f" Dropped to risk_assessed: {', '.join(data['dropped_shows'])}."
    return Result(data, text)


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = drones.list_incidents(
        ctx.conn,
        show_code=args.show,
        unit_code=args.unit,
        status=args.status,
        severity=args.severity,
    )
    return Result(rows, _incident_table(rows))


def _incident_review(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.review_incident(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Incident {data['code']} under review.")


def _incident_resolve(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.resolve_incident(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        resolution=args.resolution,
        resolved_by=args.resolved_by,
    )
    return Result(data, f"Incident {data['code']} resolved by {data['resolved_by']}.")


def _maintenance_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"cost_cents": "cost"}),
        [
            ("code", "Job"),
            ("unit_code", "Unit"),
            ("kind", "Kind"),
            ("technician", "Technician"),
            ("scheduled_on", "Scheduled"),
            ("completed_on", "Completed"),
            ("cost", "Cost"),
            ("status", "Status"),
        ],
    )


def _maintenance_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.add_maintenance(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        unit_code=args.unit,
        kind=args.kind,
        scheduled_on=args.scheduled_on,
        cost_cents=parse_cents(args.cost, "cost"),
        technician=args.technician,
        notes=args.notes,
    )
    return Result(
        data,
        f"Maintenance {data['code']} ({data['kind']}) on {data['unit_code']}"
        f" scheduled {data['scheduled_on']}, estimate"
        f" {format_cents(int(data['cost_cents']))}.",
    )


def _maintenance_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = drones.list_maintenance(
        ctx.conn, unit_code=args.unit, status=args.status, kind=args.kind
    )
    return Result(rows, _maintenance_table(rows))


def _maintenance_start(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.start_maintenance(ctx.conn, ctx.require_actor(), args.code)
    text = f"Maintenance {data['code']} started."
    if data["unit_status"] == "maintenance":
        text += f" Unit {data['unit_code']} is in maintenance."
    return Result(data, text)


def _maintenance_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.complete_maintenance(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        completed_on=args.completed_on,
        cost_cents=parse_cents(args.cost, "cost") if args.cost is not None else None,
    )
    return Result(
        data,
        f"Maintenance {data['code']} completed {data['completed_on']} at"
        f" {format_cents(int(data['cost_cents']))}; unit {data['unit_code']}"
        f" is {data['unit_status']}.",
    )


def _maintenance_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.cancel_maintenance(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Maintenance {data['code']} cancelled.")


def _hire_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"fee_cents": "fee", "deposit_cents": "deposit"}),
        [
            ("code", "Hire"),
            ("unit_code", "Unit"),
            ("hirer", "Hirer"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("fee", "Fee"),
            ("deposit", "Deposit"),
            ("condition_out", "Out"),
            ("condition_in", "In"),
            ("returned_on", "Returned"),
            ("status", "Status"),
        ],
    )


def _hire_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.add_hire(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        unit_code=args.unit,
        hirer=args.hirer,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        fee_cents=parse_cents(args.fee, "fee"),
        deposit_cents=parse_cents(args.deposit, "deposit"),
        condition_out=args.condition_out,
        notes=args.notes,
    )
    return Result(
        data,
        f"Hire {data['code']}: {data['unit_code']} to {data['hirer']}"
        f" {data['starts_on']} to {data['ends_on']}, fee"
        f" {format_cents(int(data['fee_cents']))}.",
    )


def _hire_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = drones.list_hires(ctx.conn, unit_code=args.unit, status=args.status)
    return Result(rows, _hire_table(rows))


def _hire_out(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.hire_out(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Hire {data['code']} out with {data['unit_code']}.")


def _hire_return(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.hire_return(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        condition_in=args.condition_in,
        returned_on=args.returned_on,
    )
    text = (
        f"Hire {data['code']} returned {data['returned_on']}; {data['unit_code']}"
        f" condition in: {data['condition_in']}."
    )
    if data["incident_code"]:
        text += (
            f" Incident {data['incident_code']} opened, maintenance"
            f" {data['maintenance_code']} in progress; unit is {data['unit_status']}."
        )
    return Result(data, text)


def _hire_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.hire_cancel(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Hire {data['code']} cancelled.")


def _gate_lines(data: dict[str, Any], heading: str) -> list[str]:
    lines = [heading]
    if data["sorties"]:
        lines.append(
            table(
                data["sorties"],
                [
                    ("sequence", "Seq"),
                    ("unit_code", "Unit"),
                    ("battery_code", "Battery"),
                    ("zone_code", "Zone"),
                    ("altitude_m", "Alt m"),
                    ("altitude_cap_m", "Cap m"),
                    ("duration_minutes", "Min"),
                    ("estimated_consumption_pct", "Est %"),
                ],
            )
        )
    if data["batteries"]:
        lines.append(
            table(
                data["batteries"],
                [
                    ("battery_code", "Battery"),
                    ("charge_pct", "Charge %"),
                    ("planned_drain_pct", "Drain %"),
                    ("landing_charge_pct", "Landing %"),
                    ("health_pct", "Health %"),
                    ("cycles", "Cycles"),
                ],
            )
        )
    if data["weather"] is not None:
        weather = data["weather"]
        lines.append(
            f"Latest weather {weather['code']} at {weather['recorded_at']}:"
            f" wind {weather['wind_kmh']} gusting {weather['gust_kmh']} km/h,"
            f" visibility {weather['visibility_m']} m"
            f" ({'within limits' if weather['within_limits'] else 'OUTSIDE limits'})."
        )
    for blocker in data["blockers"]:
        lines.append(f"BLOCKER {blocker['code']}: {blocker['message']}")
    for warning in data["warnings"]:
        lines.append(f"warning {warning['code']}: {warning['message']}")
    lines.append(
        f"{data['blocker_count']} blocker(s), {data['warning_count']} warning(s);"
        f" overall {'READY' if data['ready'] else 'NOT READY'}."
    )
    return lines


def _readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.readiness(ctx.conn, args.show, as_of=args.as_of)
    heading = (
        f"Drone readiness for {data['show_code']} ({data['production_code']},"
        f" {data['status']}) as of {data['as_of']}"
    )
    return Result(data, "\n".join(_gate_lines(data, heading)), exit_code=0 if data["ready"] else 1)


def _performance_readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.performance_readiness(ctx.conn, args.show, args.performance)
    lines = [
        f"Drone readiness for {data['show_code']} at {data['production_code']}"
        f" performance #{data['performance_id']} at {data['performance_starts_at']}"
        f" (show {data['show_status']})",
        table(
            data["checks"],
            [
                ("kind", "Check"),
                ("result", "Result"),
                ("code", "Record"),
                ("checked_at", "Checked"),
            ],
        ),
    ]
    if data["weather"] is not None:
        weather = data["weather"]
        lines.append(
            f"Weather {weather['code']} at {weather['recorded_at']}:"
            f" wind {weather['wind_kmh']} gusting {weather['gust_kmh']} km/h,"
            f" visibility {weather['visibility_m']} m"
            f" ({'within limits' if weather['within_limits'] else 'OUTSIDE limits'})."
        )
    for blocker in data["blockers"]:
        lines.append(f"BLOCKER {blocker['code']}: {blocker['message']}")
    for warning in data["warnings"]:
        lines.append(f"warning {warning['code']}: {warning['message']}")
    lines.append(
        f"{data['blocker_count']} blocker(s), {data['warning_count']} warning(s);"
        f" overall {'READY' if data['ready'] else 'NOT READY'}."
    )
    return Result(data, "\n".join(lines), exit_code=0 if data["ready"] else 1)


def _inspection_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.inspection_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    rows = [{**row, "state": "overdue"} for row in data["overdue"]] + [
        {**row, "state": "due soon"} for row in data["due_soon"]
    ]
    text = table(
        rows,
        [
            ("unit_code", "Unit"),
            ("aircraft_class", "Class"),
            ("status", "State"),
            ("last_inspection_on", "Last inspected"),
            ("due_on", "Due"),
            ("days_overdue", "Days overdue"),
            ("days_until_due", "Days left"),
            ("state", "Inspection"),
        ],
    )
    text += (
        f"\n{data['overdue_count']} overdue, {data['due_soon_count']} due within"
        f" {data['within_days']} day(s) of {data['as_of']}."
    )
    return Result(data, text, exit_code=1 if data["overdue_count"] else 0)


def _battery_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.battery_report(ctx.conn)
    counts = data["counts"]
    lines = [
        f"Batteries: {counts['available']} available, {counts['charging']} charging,"
        f" {counts['quarantined']} quarantined, {counts['retired']} retired;"
        f" {data['usable_count']} usable of {data['live_count']} live,"
        f" live value {format_cents(int(data['live_value_cents']))}.",
        f"Average health {int(data['average_health_pct_x10']) / 10:.1f}%,"
        f" average charge {int(data['average_charge_pct_x10']) / 10:.1f}%,"
        f" {data['total_cycles']} total cycles;"
        f" {data['retirement_due_count']} due retirement,"
        f" {data['low_charge_count']} below the takeoff charge floor.",
    ]
    if data["retirement_due"]:
        lines += ["", _battery_table(data["retirement_due"])]
    if data["low_charge"]:
        lines += ["", _battery_table(data["low_charge"])]
    return Result(data, "\n".join(lines), exit_code=1 if data["retirement_due_count"] else 0)


def _flight_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.flight_report(ctx.conn)
    lines = [
        f"Total flight time {data['total_flight_minutes']} min"
        f" ({_hours(int(data['total_flight_hours_x10']))}) across the fleet;"
        f" {data['total_pilot_minutes']} PIC minute(s),"
        f" {data['total_flown_show_minutes']} flown show minute(s).",
    ]
    if data["units"]:
        rows = []
        for row in data["units"]:
            item = dict(row)
            item["flight_hours"] = _hours(int(row["flight_hours_x10"]))
            rows.append(item)
        lines += [
            "",
            table(
                rows,
                [
                    ("unit_code", "Unit"),
                    ("aircraft_class", "Class"),
                    ("flight_minutes", "Minutes"),
                    ("flight_hours", "Hours"),
                    ("flown_sortie_count", "Sorties"),
                    ("status", "Status"),
                ],
            ),
        ]
    if data["pilots"]:
        rows = []
        for row in data["pilots"]:
            item = dict(row)
            item["flight_hours"] = _hours(int(row["flight_hours_x10"]))
            rows.append(item)
        lines += [
            "",
            table(
                rows,
                [
                    ("pilot_code", "Licence"),
                    ("person_code", "Person"),
                    ("licence_class", "Class"),
                    ("flight_minutes", "Minutes"),
                    ("flight_hours", "Hours"),
                    ("status", "Status"),
                ],
            ),
        ]
    if data["shows"]:
        lines += [
            "",
            table(
                data["shows"],
                [
                    ("show_code", "Show"),
                    ("production_code", "Production"),
                    ("planned_minutes", "Planned min"),
                    ("flown_minutes", "Flown min"),
                    ("status", "Status"),
                ],
            ),
        ]
    return Result(data, "\n".join(lines))


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = drones.digest(ctx.conn, as_of=args.as_of)
    units = data["unit_counts"]
    shows = data["show_counts"]
    incidents = data["open_incidents_by_severity"]
    lines = [
        f"Units: {units['active']} active, {units['maintenance']} in maintenance,"
        f" {units['retired']} retired; live fleet value"
        f" {format_cents(int(data['fleet_value_cents']))}, in maintenance"
        f" {format_cents(int(data['value_in_maintenance_cents']))};"
        f" total flight time {data['total_flight_minutes']} min"
        f" ({_hours(int(data['total_flight_hours_x10']))}).",
        f"Shows: {shows['draft']} draft, {shows['risk_assessed']} risk assessed,"
        f" {shows['approved']} approved, {shows['flown']} flown,"
        f" {shows['retired']} retired; {data['shows_not_ready_count']} not ready,"
        f" {data['approved_blocked_count']} approved but blocked.",
        f"Maintenance spend {format_cents(int(data['maintenance_spend_cents']))};"
        f" open incidents {incidents['low']} low, {incidents['medium']} medium,"
        f" {incidents['high']} high, {incidents['critical']} critical.",
        f"Licences: {data['expiring_licence_count']} expiring within"
        f" 30 days, {data['expired_licence_count']} expired."
        f" Inspections: {data['overdue_inspection_count']} overdue,"
        f" {data['due_soon_inspection_count']} due soon.",
        f"Batteries: {data['battery_live_count']} live worth"
        f" {format_cents(int(data['battery_value_cents']))}, average health"
        f" {int(data['battery_average_health_pct_x10']) / 10:.1f}%,"
        f" {data['battery_retirement_due_count']} due retirement,"
        f" {data['battery_low_charge_count']} below takeoff charge.",
        f"Hires: {data['hires_out_count']} out, {data['overdue_hire_count']} overdue;"
        f" live fees {format_cents(int(data['live_hire_fee_cents']))}, deposits"
        f" {format_cents(int(data['live_hire_deposit_cents']))}.",
    ]
    if data["overdue_hires"]:
        lines += ["", _hire_table(data["overdue_hires"])]
    if data["expiring_licences"]:
        lines += [
            "",
            table(
                data["expiring_licences"],
                [
                    ("code", "Licence"),
                    ("person_code", "Person"),
                    ("licence_class", "Class"),
                    ("expires_on", "Expires"),
                    ("days_until_expiry", "Days left"),
                ],
            ),
        ]
    for entry in data["shows_not_ready"]:
        lines.append(
            f"Not ready {entry['show_code']} ({entry['status']}):"
            f" {entry['blocker_count']} blocker(s)."
        )
    return Result(data, "\n".join(lines), exit_code=1 if data["attention_count"] else 0)
