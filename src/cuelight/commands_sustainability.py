"""CLI commands for environmental sustainability."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import sustainability
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import key_values, table
from cuelight.sustainability import format_grams, format_quantity, parse_grams, parse_quantity
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _factor_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("source_kind", "Source"),
            ("unit", "Unit"),
            ("grams_per_unit", "g/unit"),
            ("effective_from", "From"),
            ("effective_to", "To"),
            ("activity_count", "Used"),
        ],
    )


def _meter_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Code"),
            ("venue_code", "Venue"),
            ("utility", "Utility"),
            ("unit", "Unit"),
            ("serial", "Serial"),
            ("installed_on", "Installed"),
            ("last_read_on", "Last read"),
            ("last_reading_value", "Reading"),
            ("status", "Status"),
        ],
    )


def _reading_table(rows: list[dict[str, Any]]) -> str:
    shown = [
        {
            **row,
            "grams": format_grams(int(row["grams_co2e"]))
            if row["grams_co2e"] is not None
            else None,
        }
        for row in rows
    ]
    return table(
        shown,
        [
            ("id", "ID"),
            ("meter_code", "Meter"),
            ("read_on", "Read"),
            ("reading_value", "Dial"),
            ("kind", "Kind"),
            ("consumption_units", "Used"),
            ("period_days", "Days"),
            ("grams", "CO2e"),
            ("factor_code", "Factor"),
        ],
    )


def _activity_table(rows: list[dict[str, Any]]) -> str:
    shown = [
        {
            **row,
            "quantity": f"{format_quantity(int(row['quantity_milliunits']))} {row['unit']}",
            "grams": format_grams(int(row["grams_co2e"])),
        }
        for row in rows
    ]
    return table(
        shown,
        [
            ("id", "ID"),
            ("occurred_on", "Date"),
            ("production_code", "Production"),
            ("category", "Category"),
            ("source_kind", "Source"),
            ("quantity", "Quantity"),
            ("grams", "CO2e"),
            ("description", "Description"),
            ("status", "Status"),
        ],
    )


def _budget_table(rows: list[dict[str, Any]]) -> str:
    shown = [
        {
            **row,
            "budget": format_grams(int(row["budget_grams"])),
            "actual": format_grams(int(row["actual_grams"])),
            "remaining": format_grams(int(row["remaining_grams"])),
            "used": format_bp(int(row["used_bp"])) if row["used_bp"] is not None else None,
        }
        for row in rows
    ]
    return table(
        shown,
        [
            ("production_code", "Production"),
            ("budget", "Budget"),
            ("actual", "Actual"),
            ("remaining", "Remaining"),
            ("used", "Used"),
            ("state", "State"),
            ("revision", "Rev"),
        ],
    )


def _initiative_table(rows: list[dict[str, Any]]) -> str:
    shown = [
        {
            **row,
            "estimated": format_grams(int(row["estimated_saving_grams"])),
            "verified": format_grams(int(row["verified_saving_grams"]))
            if row["verified_saving_grams"] is not None
            else None,
            "cost": format_cents(int(row["cost_cents"])),
        }
        for row in rows
    ]
    return table(
        shown,
        [
            ("code", "Code"),
            ("title", "Title"),
            ("category", "Category"),
            ("production_code", "Production"),
            ("venue_code", "Venue"),
            ("status", "Status"),
            ("estimated", "Est. saving"),
            ("verified", "Verified"),
            ("cost", "Cost"),
        ],
    )


def _offset_table(rows: list[dict[str, Any]]) -> str:
    shown = [
        {
            **row,
            "purchased": format_grams(int(row["grams_purchased"])),
            "retired": format_grams(int(row["retired_grams"])),
            "remaining": format_grams(int(row["remaining_grams"])),
            "price": format_cents(int(row["price_cents"])),
        }
        for row in rows
    ]
    return table(
        shown,
        [
            ("code", "Code"),
            ("provider", "Provider"),
            ("project", "Project"),
            ("vintage_year", "Vintage"),
            ("purchased", "Bought"),
            ("retired", "Retired"),
            ("remaining", "Held"),
            ("price", "Price"),
            ("status", "Status"),
        ],
    )


def _factor_add(ctx: Context, args: argparse.Namespace) -> Result:
    factor = sustainability.add_factor(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        source_kind=args.source_kind,
        unit=args.unit,
        grams_per_unit=args.grams_per_unit,
        effective_from=args.effective_from,
        effective_to=args.effective_to,
        source=args.source,
    )
    return Result(factor, _factor_table([factor]))


def _factor_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sustainability.list_factors(ctx.conn, source_kind=args.source_kind, on=args.on)
    return Result(rows, _factor_table(rows))


def _factor_close(ctx: Context, args: argparse.Namespace) -> Result:
    factor = sustainability.close_factor(
        ctx.conn, ctx.require_actor(), args.code, effective_to=args.effective_to
    )
    return Result(factor, _factor_table([factor]))


def _meter_add(ctx: Context, args: argparse.Namespace) -> Result:
    meter = sustainability.add_meter(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        code=args.code,
        utility=args.utility,
        unit=args.unit,
        installed_on=args.installed_on,
        serial=args.serial,
        rollover_at=args.rollover_at,
    )
    return Result(meter, _meter_table([meter]))


def _meter_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sustainability.list_meters(
        ctx.conn, venue_code=args.venue, utility=args.utility, status=args.status
    )
    return Result(rows, _meter_table(rows))


def _meter_retire(ctx: Context, args: argparse.Namespace) -> Result:
    meter = sustainability.retire_meter(
        ctx.conn, ctx.require_actor(), args.code, retired_on=args.retired_on
    )
    return Result(meter, _meter_table([meter]))


def _reading_add(ctx: Context, args: argparse.Namespace) -> Result:
    reading = sustainability.add_reading(
        ctx.conn,
        ctx.require_actor(),
        meter_code=args.meter,
        read_on=args.read_on,
        reading_value=args.reading_value,
        kind=args.kind,
        notes=args.notes,
    )
    return Result(reading, _reading_table([reading]))


def _reading_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sustainability.list_readings(
        ctx.conn, meter_code=args.meter, since=args.since, until=args.until
    )
    return Result(rows, _reading_table(rows))


def _activity_add(ctx: Context, args: argparse.Namespace) -> Result:
    activity = sustainability.add_activity(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        source_kind=args.source_kind,
        unit=args.unit,
        occurred_on=args.occurred_on,
        description=args.description,
        quantity_milliunits=parse_quantity(args.quantity),
    )
    return Result(activity, _activity_table([activity]))


def _activity_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sustainability.list_activities(
        ctx.conn,
        production_code=args.production,
        category=args.category,
        status=args.status,
        since=args.since,
        until=args.until,
    )
    return Result(rows, _activity_table(rows))


def _activity_void(ctx: Context, args: argparse.Namespace) -> Result:
    activity = sustainability.void_activity(
        ctx.conn, ctx.require_actor(), args.id, voided_on=args.voided_on, reason=args.reason
    )
    return Result(activity, _activity_table([activity]))


def _budget_set(ctx: Context, args: argparse.Namespace) -> Result:
    budget = sustainability.set_budget(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        budget_grams=parse_grams(args.budget, "budget"),
        alert_threshold_bp=parse_percent_bp(args.alert_at, "alert_at"),
        notes=args.notes,
    )
    return Result(budget, _budget_table([budget]))


def _budget_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sustainability.budget_report(ctx.conn)
    return Result(rows, _budget_table(rows))


def _footprint(ctx: Context, args: argparse.Namespace) -> Result:
    report = sustainability.footprint_report(ctx.conn, args.production)
    lines = [
        f"Footprint for {report['production_code']} ({report['title']}):"
        f" {format_grams(int(report['gross_grams']))} over"
        f" {report['activities']} activit(ies)."
    ]
    if report["by_category"]:
        shown = [
            {
                **row,
                "grams": format_grams(int(row["grams_co2e"])),
                "share": format_bp(int(row["share_bp"])) if row["share_bp"] is not None else None,
            }
            for row in report["by_category"]
        ]
        lines.append(
            table(
                shown,
                [
                    ("category", "Category"),
                    ("grams", "CO2e"),
                    ("share", "Share"),
                    ("activities", "Activities"),
                ],
            )
        )
    waste = report["waste"]
    if waste["diversion_bp"] is not None:
        lines.append(
            f"Waste diversion: {format_bp(int(waste['diversion_bp']))}"
            f" of {format_quantity(int(waste['total_millikg']))} kg."
        )
    if report["budget"] is not None:
        lines.append(_budget_table([report["budget"]]))
    net = report["net"]
    lines.append(
        f"Offsets retired {format_grams(int(net['retired_grams']))};"
        f" net {format_grams(int(net['net_grams']))}."
    )
    return Result(report, "\n".join(lines))


def _waste(ctx: Context, args: argparse.Namespace) -> Result:
    report = sustainability.waste_diversion(ctx.conn, args.production)
    shown = [
        {
            **row,
            "quantity": f"{format_quantity(int(row['quantity_milliunits']))} kg",
            "grams": format_grams(int(row["grams_co2e"])),
        }
        for row in report["streams"]
    ]
    lines = [table(shown, [("source_kind", "Stream"), ("quantity", "Quantity"), ("grams", "CO2e")])]
    rate = report["diversion_bp"]
    lines.append(
        f"Diversion rate: {format_bp(int(rate)) if rate is not None else 'no waste recorded'}"
        f" ({format_quantity(int(report['diverted_millikg']))} of"
        f" {format_quantity(int(report['total_millikg']))} kg diverted)."
    )
    return Result(report, "\n".join(lines))


def _venue_energy(ctx: Context, args: argparse.Namespace) -> Result:
    report = sustainability.venue_energy_report(
        ctx.conn, args.venue, since=args.since, until=args.until
    )
    shown = [
        {
            **row,
            "consumption": f"{row['consumption_units']} {row['unit']}",
            "per_show": (
                f"{format_quantity(int(row['consumption_per_performance_milliunits']))}"
                f" {row['unit']}"
                if row["consumption_per_performance_milliunits"] is not None
                else None
            ),
            "grams": format_grams(int(row["grams_co2e"])),
        }
        for row in report["meters"]
    ]
    lines = [
        f"Venue {report['venue_code']}: {report['performances']} performed"
        f" performance(s), {format_grams(int(report['total_grams_co2e']))} metered CO2e"
        f" ({report['unconverted_readings']} reading(s) without a factor).",
        table(
            shown,
            [
                ("meter_code", "Meter"),
                ("utility", "Utility"),
                ("consumption", "Consumption"),
                ("per_show", "Per show"),
                ("grams", "CO2e"),
                ("readings", "Readings"),
            ],
        ),
    ]
    return Result(report, "\n".join(lines))


def _initiative_add(ctx: Context, args: argparse.Namespace) -> Result:
    initiative = sustainability.add_initiative(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        title=args.title,
        category=args.category,
        proposed_on=args.proposed_on,
        production_code=args.production,
        venue_code=args.venue,
        owner_code=args.owner,
        estimated_saving_grams=parse_grams(args.estimated_saving, "estimated_saving")
        if args.estimated_saving is not None
        else 0,
        cost_cents=parse_cents(args.cost, "cost"),
    )
    return Result(initiative, _initiative_table([initiative]))


def _initiative_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sustainability.list_initiatives(
        ctx.conn, status=args.status, category=args.category, production_code=args.production
    )
    return Result(rows, _initiative_table(rows))


def _initiative_status(ctx: Context, args: argparse.Namespace) -> Result:
    initiative = sustainability.set_initiative_status(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.status,
        on=args.on,
        verified_saving_grams=parse_grams(args.verified_saving, "verified_saving")
        if args.verified_saving is not None
        else None,
        actual_cost_cents=parse_cents(args.actual_cost, "actual_cost")
        if args.actual_cost is not None
        else None,
        note=args.note,
    )
    return Result(initiative, _initiative_table([initiative]))


def _initiatives_report(ctx: Context, args: argparse.Namespace) -> Result:
    report = sustainability.initiatives_report(ctx.conn)
    shown = [
        {
            **row,
            "estimated": format_grams(int(row["estimated_grams"])),
            "verified": format_grams(int(row["verified_grams"])),
            "cost": format_cents(int(row["cost_cents"])),
        }
        for row in report["by_status"]
    ]
    lines = [
        table(
            shown,
            [
                ("status", "Status"),
                ("initiatives", "Count"),
                ("estimated", "Est. saving"),
                ("verified", "Verified"),
                ("cost", "Cost"),
            ],
        )
    ]
    per_tonne = report["cost_per_tonne_cents"]
    lines.append(
        f"Verified savings {format_grams(int(report['verified_grams']))} for"
        f" {format_cents(int(report['completed_cost_cents']))}"
        + (f" ({format_cents(int(per_tonne))} per tonne)." if per_tonne is not None else ".")
    )
    return Result(report, "\n".join(lines))


def _offset_buy(ctx: Context, args: argparse.Namespace) -> Result:
    offset = sustainability.buy_offset(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        provider=args.provider,
        project=args.project,
        vintage_year=args.vintage_year,
        grams_purchased=parse_grams(args.amount, "amount"),
        purchased_on=args.purchased_on,
        price_cents=parse_cents(args.price, "price"),
        notes=args.notes,
    )
    return Result(offset, _offset_table([offset]))


def _offset_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = sustainability.list_offsets(ctx.conn)
    return Result(rows, _offset_table(rows))


def _offset_retire(ctx: Context, args: argparse.Namespace) -> Result:
    retirement = sustainability.retire_offset(
        ctx.conn,
        ctx.require_actor(),
        offset_code=args.code,
        grams=parse_grams(args.amount, "amount"),
        retired_on=args.retired_on,
        production_code=args.production,
        season_code=args.season,
        reference=args.reference,
    )
    shown = {**retirement, "amount": format_grams(int(retirement["grams"]))}
    return Result(
        retirement,
        key_values(
            shown,
            [
                ("id", "Retirement"),
                ("offset_code", "Batch"),
                ("production_code", "Production"),
                ("season_code", "Season"),
                ("amount", "Retired"),
                ("retired_on", "Date"),
                ("reference", "Reference"),
            ],
        ),
    )


def _offset_ledger(ctx: Context, args: argparse.Namespace) -> Result:
    report = sustainability.offset_ledger_report(ctx.conn)
    lines = [_offset_table(report["batches"])]
    per_tonne = report["price_per_tonne_cents"]
    lines.append(
        f"Bought {format_grams(int(report['purchased_grams']))},"
        f" retired {format_grams(int(report['retired_grams']))},"
        f" held {format_grams(int(report['held_grams']))};"
        f" spend {format_cents(int(report['spend_cents']))}"
        + (f" ({format_cents(int(per_tonne))} per tonne)." if per_tonne is not None else ".")
    )
    return Result(report, "\n".join(lines))


def _net_position(ctx: Context, args: argparse.Namespace) -> Result:
    if args.season is None and args.production is None:
        raise ValidationError("name a production or pass --season", code="retirement_target")
    if args.season is not None:
        report = sustainability.season_net_position(ctx.conn, args.season)
        label = f"Season {report['season_code']}"
    else:
        report = sustainability.net_position(ctx.conn, args.production)
        label = f"Production {report['production_code']}"
    coverage = report["coverage_bp"]
    text = (
        f"{label}: gross {format_grams(int(report['gross_grams']))},"
        f" offsets retired {format_grams(int(report['retired_grams']))}"
        + (f" ({format_bp(int(coverage))} covered)" if coverage is not None else "")
        + f", net {format_grams(int(report['net_grams']))}"
        + (" -- carbon neutral." if report["carbon_neutral"] else ".")
    )
    return Result(report, text)


def register(subparsers: Any) -> None:
    """Register the ``sustainability`` command group."""
    group = add_group(subparsers, "sustainability", "Carbon accounting and sustainability")

    factor_add = add_command(group, "factor-add", "Register an emission factor", _factor_add)
    factor_add.add_argument("code")
    factor_add.add_argument("name")
    factor_add.add_argument("source_kind", choices=sustainability.SOURCE_KINDS)
    factor_add.add_argument("unit", choices=sustainability.UNITS)
    factor_add.add_argument("grams_per_unit", type=int)
    factor_add.add_argument("effective_from")
    factor_add.add_argument("--effective-to")
    factor_add.add_argument("--source", default="")

    factor_list = add_command(group, "factor-list", "List emission factors", _factor_list)
    factor_list.add_argument("--source-kind", choices=sustainability.SOURCE_KINDS)
    factor_list.add_argument("--on")

    factor_close = add_command(group, "factor-close", "End a factor's reign", _factor_close)
    factor_close.add_argument("code")
    factor_close.add_argument("effective_to")

    meter_add = add_command(group, "meter-add", "Register a utility meter", _meter_add)
    meter_add.add_argument("venue")
    meter_add.add_argument("code")
    meter_add.add_argument("utility", choices=sustainability.UTILITIES)
    meter_add.add_argument("unit", choices=("kwh", "litre", "cubic_metre"))
    meter_add.add_argument("installed_on")
    meter_add.add_argument("--serial", default="")
    meter_add.add_argument("--rollover-at", type=int)

    meter_list = add_command(group, "meter-list", "List utility meters", _meter_list)
    meter_list.add_argument("--venue")
    meter_list.add_argument("--utility", choices=sustainability.UTILITIES)
    meter_list.add_argument("--status", choices=("active", "retired"))

    meter_retire = add_command(group, "meter-retire", "Retire a meter", _meter_retire)
    meter_retire.add_argument("code")
    meter_retire.add_argument("retired_on")

    reading_add = add_command(group, "reading-add", "Record a meter reading", _reading_add)
    reading_add.add_argument("meter")
    reading_add.add_argument("read_on")
    reading_add.add_argument("reading_value", type=int)
    reading_add.add_argument("--kind", choices=sustainability.READING_KINDS, default="actual")
    reading_add.add_argument("--notes", default="")

    reading_list = add_command(group, "reading-list", "List meter readings", _reading_list)
    reading_list.add_argument("--meter")
    reading_list.add_argument("--since")
    reading_list.add_argument("--until")

    activity_add = add_command(group, "activity-add", "Record an emission", _activity_add)
    activity_add.add_argument("production")
    activity_add.add_argument("source_kind", choices=sustainability.SOURCE_KINDS)
    activity_add.add_argument("unit", choices=sustainability.UNITS)
    activity_add.add_argument("occurred_on")
    activity_add.add_argument("quantity", help="decimal quantity, e.g. 1250.5")
    activity_add.add_argument("description")

    activity_list = add_command(group, "activity-list", "List emissions", _activity_list)
    activity_list.add_argument("--production")
    activity_list.add_argument("--category", choices=sustainability.CATEGORIES)
    activity_list.add_argument("--status", choices=sustainability.ACTIVITY_STATUSES)
    activity_list.add_argument("--since")
    activity_list.add_argument("--until")

    activity_void = add_command(group, "activity-void", "Void a mistaken emission", _activity_void)
    activity_void.add_argument("id", type=int)
    activity_void.add_argument("voided_on")
    activity_void.add_argument("--reason", required=True)

    budget_set = add_command(group, "budget-set", "Set a production carbon budget", _budget_set)
    budget_set.add_argument("production")
    budget_set.add_argument("budget", help="mass like 500kg or 12t")
    budget_set.add_argument("--alert-at", default="80")
    budget_set.add_argument("--notes", default="")

    add_command(group, "budget-list", "Budgets against actual", _budget_list)

    footprint = add_command(group, "footprint", "Production footprint report", _footprint)
    footprint.add_argument("production")

    waste = add_command(group, "waste", "Waste diversion report", _waste)
    waste.add_argument("production")

    venue_energy = add_command(group, "venue-energy", "Venue energy per show", _venue_energy)
    venue_energy.add_argument("venue")
    venue_energy.add_argument("--since")
    venue_energy.add_argument("--until")

    initiative_add = add_command(
        group, "initiative-add", "Propose a reduction initiative", _initiative_add
    )
    initiative_add.add_argument("code")
    initiative_add.add_argument("title")
    initiative_add.add_argument("category", choices=sustainability.CATEGORIES)
    initiative_add.add_argument("proposed_on")
    initiative_add.add_argument("--production")
    initiative_add.add_argument("--venue")
    initiative_add.add_argument("--owner")
    initiative_add.add_argument("--estimated-saving", help="mass like 500kg or 2t")
    initiative_add.add_argument("--cost", default="0")

    initiative_list = add_command(group, "initiative-list", "List initiatives", _initiative_list)
    initiative_list.add_argument("--status", choices=sustainability.INITIATIVE_STATUSES)
    initiative_list.add_argument("--category", choices=sustainability.CATEGORIES)
    initiative_list.add_argument("--production")

    initiative_status = add_command(
        group, "initiative-status", "Advance an initiative", _initiative_status
    )
    initiative_status.add_argument("code")
    initiative_status.add_argument("status", choices=sustainability.INITIATIVE_STATUSES)
    initiative_status.add_argument("on")
    initiative_status.add_argument("--verified-saving", help="mass like 500kg or 2t")
    initiative_status.add_argument("--actual-cost")
    initiative_status.add_argument("--note", default="")

    add_command(group, "initiatives", "Initiative savings report", _initiatives_report)

    offset_buy = add_command(group, "offset-buy", "Buy a batch of offsets", _offset_buy)
    offset_buy.add_argument("code")
    offset_buy.add_argument("provider")
    offset_buy.add_argument("project")
    offset_buy.add_argument("vintage_year", type=int)
    offset_buy.add_argument("amount", help="mass like 500kg or 12t")
    offset_buy.add_argument("purchased_on")
    offset_buy.add_argument("--price", default="0")
    offset_buy.add_argument("--notes", default="")

    add_command(group, "offset-list", "List offset batches", _offset_list)

    offset_retire = add_command(
        group, "offset-retire", "Retire offsets against a show/season", _offset_retire
    )
    offset_retire.add_argument("code")
    offset_retire.add_argument("amount", help="mass like 500kg or 12t")
    offset_retire.add_argument("retired_on")
    offset_retire.add_argument("--production")
    offset_retire.add_argument("--season")
    offset_retire.add_argument("--reference", default="")

    add_command(group, "offset-ledger", "Offset book report", _offset_ledger)

    net = add_command(group, "net-position", "Gross vs offsets vs net", _net_position)
    net.add_argument("production", nargs="?")
    net.add_argument("--season")
