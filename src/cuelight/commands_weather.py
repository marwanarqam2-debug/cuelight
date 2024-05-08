"""CLI commands for outdoor weather operations."""

from __future__ import annotations

import argparse
import re
from typing import Any

from cuelight import weather
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_percent_bp

_X10_RE = re.compile(r"^(-?)(\d+)(?:\.(\d))?$")


def _x10(value: str | None, field: str) -> int | None:
    """Parse a one-decimal number into scaled tenths (``32.5`` -> 325)."""
    if value is None:
        return None
    match = _X10_RE.match(value.strip())
    if match is None:
        raise ValidationError(f"{field} must be a number like 32.5", code="bad_number")
    sign, whole, frac = match.groups()
    scaled = int(whole) * 10 + int(frac or 0)
    return -scaled if sign else scaled


def _x10_required(value: str, field: str) -> int:
    parsed = _x10(value, field)
    assert parsed is not None
    return parsed


def _shown_x10(value: Any, unit: str) -> str:
    if value is None:
        return "-"
    scaled = int(value)
    sign = "-" if scaled < 0 else ""
    return f"{sign}{abs(scaled) // 10}.{abs(scaled) % 10}{unit}"


def _money(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    shown = dict(row)
    for key in keys:
        if shown.get(key) is not None:
            shown[key] = format_cents(int(shown[key]))
    return shown


def _source_text(source: dict[str, Any]) -> str:
    return key_values(
        source,
        [
            ("code", "Source"),
            ("name", "Name"),
            ("venue_code", "Venue"),
            ("kind", "Kind"),
            ("provider", "Provider"),
            ("location", "Location"),
            ("status", "Status"),
            ("last_checked_at", "Last checked"),
            ("forecasts", "Forecasts"),
            ("observations", "Observations"),
            ("latest_forecast_at", "Latest forecast"),
            ("latest_observation_at", "Latest observation"),
        ],
    )


def _reading_row(row: dict[str, Any]) -> dict[str, Any]:
    shown = dict(row)
    shown["wind"] = _shown_x10(row.get("wind_kph_x10"), "km/h")
    shown["gust"] = _shown_x10(row.get("gust_kph_x10"), "km/h")
    shown["rain"] = _shown_x10(row.get("rain_mm_x10"), "mm")
    shown["lightning"] = _shown_x10(row.get("lightning_km_x10"), "km")
    if row.get("rain_probability_bp") is not None:
        bp = int(row["rain_probability_bp"])
        shown["rain_probability"] = f"{bp // 100}.{bp % 100:02d}%"
    if row.get("temp_c_x10") is not None:
        shown["temp"] = _shown_x10(row["temp_c_x10"], "C")
    if row.get("temp_min_c_x10") is not None:
        shown["temp"] = (
            f"{_shown_x10(row['temp_min_c_x10'], 'C')}.."
            f"{_shown_x10(row['temp_max_c_x10'], 'C')}"
        )
    return shown


def _limits_text(limits: dict[str, Any]) -> str:
    shown = dict(limits)
    shown["max_wind"] = _shown_x10(limits["max_wind_kph_x10"], "km/h")
    shown["max_gust"] = _shown_x10(limits["max_gust_kph_x10"], "km/h")
    bp = int(limits["max_rain_probability_bp"])
    shown["max_rain_probability"] = f"{bp // 100}.{bp % 100:02d}%"
    shown["max_rain"] = _shown_x10(limits["max_rain_mm_x10"], "mm")
    shown["lightning_radius"] = _shown_x10(limits["lightning_radius_km_x10"], "km")
    shown["temp_range"] = (
        f"{_shown_x10(limits['min_temp_c_x10'], 'C')}.."
        f"{_shown_x10(limits['max_temp_c_x10'], 'C')}"
    )
    amber = int(limits["amber_fraction_bp"])
    shown["amber_at"] = f"{amber // 100}.{amber % 100:02d}% of limit"
    return key_values(
        shown,
        [
            ("scope", "Scope"),
            ("venue_code", "Venue"),
            ("stage_code", "Stage"),
            ("production_code", "Production"),
            ("stage_type", "Stage type"),
            ("max_wind", "Max wind"),
            ("max_gust", "Max gust"),
            ("max_rain_probability", "Max rain probability"),
            ("max_rain", "Max rain"),
            ("lightning_radius", "Lightning radius"),
            ("temp_range", "Temperature range"),
            ("max_aqi", "Max AQI"),
            ("amber_at", "Amber at"),
            ("clear_period_minutes", "Clear period (min)"),
        ],
    )


def _assessment_text(assessment: dict[str, Any]) -> str:
    lines = [
        f"Performance #{assessment['performance_id']}"
        f" ({assessment['production_code']} at {assessment['venue_code']}/"
        f"{assessment['stage_code']}, {assessment['starts_at']}):"
        f" {str(assessment['level']).upper()}",
        f"Assessed {assessment['assessed_at']}; limits scope"
        f" {assessment['limits']['scope']}; forecast"
        f" {assessment.get('forecast_id') or '-'}; observation"
        f" {assessment.get('observation_id') or '-'}",
    ]
    for reason in assessment["reasons"]:
        lines.append(f"- [{reason['level']}] {reason['message']}")
    return "\n".join(lines)


def _decision_text(decision: dict[str, Any]) -> str:
    shown = _money(decision, "refund_exposure_cents", "refunded_cents")
    text = key_values(
        shown,
        [
            ("id", "Decision"),
            ("performance_id", "Performance"),
            ("production_code", "Production"),
            ("decision", "Decision"),
            ("decided_at", "Decided"),
            ("decider", "Decider"),
            ("rationale", "Rationale"),
            ("assessment_level", "Assessment"),
            ("delay_minutes", "Delay (min)"),
            ("new_starts_at", "New curtain"),
            ("target_venue_code", "Target venue"),
            ("target_stage_code", "Target stage"),
            ("override_by", "Override by"),
            ("override_reason", "Override reason"),
            ("refund_exposure_cents", "Refund exposure"),
            ("refunded_cents", "Refunded"),
            ("status", "Status"),
        ],
    )
    if decision["tasks"]:
        text += "\n\nAudience tasks:\n" + _task_table(decision["tasks"])
    return text


def _task_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("channel", "Channel"),
            ("due_at", "Due"),
            ("status", "Status"),
            ("audience_count", "Buyers"),
            ("message", "Message"),
        ],
    )


def _hold_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("performance_id", "Performance"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("started_at", "Started"),
            ("status", "Status"),
            ("cleared_at", "Cleared"),
            ("duration_minutes", "Minutes"),
            ("automatic", "Auto"),
            ("detail", "Detail"),
        ],
    )


# -------------------------------------------------------------------- sources


def _source_add(ctx: Context, args: argparse.Namespace) -> Result:
    source = weather.add_source(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        venue_code=args.venue,
        kind=args.kind,
        provider=args.provider,
        location=args.location,
        notes=args.notes,
    )
    return Result(source, _source_text(source))


def _source_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.list_sources(ctx.conn, venue_code=args.venue, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Source"),
                ("name", "Name"),
                ("venue_code", "Venue"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("last_checked_at", "Checked"),
            ],
        ),
    )


def _source_show(ctx: Context, args: argparse.Namespace) -> Result:
    source = weather.get_source(ctx.conn, args.code)
    return Result(source, _source_text(source))


def _source_check(ctx: Context, args: argparse.Namespace) -> Result:
    source = weather.check_source(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        checked_at=args.checked_at,
        outcome=args.outcome,
        findings=args.findings,
    )
    return Result(source, _source_text(source))


def _source_checks(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.list_source_checks(ctx.conn, args.code)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("checked_at", "Checked"),
                ("checked_by", "By"),
                ("outcome", "Outcome"),
                ("findings", "Findings"),
            ],
        ),
    )


def _source_status(ctx: Context, args: argparse.Namespace) -> Result:
    source = weather.set_source_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, on=args.on, note=args.note
    )
    return Result(source, _source_text(source))


# --------------------------------------------------------- forecasts/observed


def _forecast_record(ctx: Context, args: argparse.Namespace) -> Result:
    forecast = weather.record_forecast(
        ctx.conn,
        ctx.require_actor(),
        source_code=args.source,
        issued_at=args.issued_at,
        valid_from=args.valid_from,
        valid_to=args.valid_to,
        condition=args.condition,
        wind_kph_x10=_x10_required(args.wind, "wind"),
        gust_kph_x10=_x10_required(args.gust, "gust"),
        rain_probability_bp=parse_percent_bp(args.rain_probability, "rain_probability"),
        rain_mm_x10=_x10_required(args.rain, "rain"),
        temp_min_c_x10=_x10_required(args.temp_min, "temp_min"),
        temp_max_c_x10=_x10_required(args.temp_max, "temp_max"),
        lightning_km_x10=_x10(args.lightning, "lightning"),
        aqi=args.aqi,
        summary=args.summary,
    )
    shown = _reading_row(forecast)
    return Result(
        forecast,
        f"Forecast #{forecast['id']} from {forecast['source_code']}"
        f" for {forecast['valid_from']}..{forecast['valid_to']}:"
        f" {forecast['condition']}, wind {shown['wind']}, gusts {shown['gust']},"
        f" rain {shown['rain_probability']} / {shown['rain']},"
        f" temp {shown['temp']}"
        + (f"; superseded #{forecast['superseded_id']}" if forecast["superseded_id"] else "")
        + ".",
    )


def _forecast_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.list_forecasts(
        ctx.conn, venue_code=args.venue, source_code=args.source, status=args.status
    )
    return Result(
        rows,
        table(
            [_reading_row(row) for row in rows],
            [
                ("id", "ID"),
                ("source_code", "Source"),
                ("venue_code", "Venue"),
                ("issued_at", "Issued"),
                ("valid_from", "From"),
                ("valid_to", "To"),
                ("condition", "Condition"),
                ("wind", "Wind"),
                ("gust", "Gust"),
                ("rain_probability", "Rain %"),
                ("rain", "Rain"),
                ("temp", "Temp"),
                ("lightning", "Lightning"),
                ("status", "Status"),
            ],
        ),
    )


def _observation_record(ctx: Context, args: argparse.Namespace) -> Result:
    observation = weather.record_observation(
        ctx.conn,
        ctx.require_actor(),
        source_code=args.source,
        observed_at=args.observed_at,
        condition=args.condition,
        wind_kph_x10=_x10_required(args.wind, "wind"),
        gust_kph_x10=_x10_required(args.gust, "gust"),
        rain_mm_x10=_x10_required(args.rain, "rain"),
        temp_c_x10=_x10_required(args.temp, "temp"),
        lightning_km_x10=_x10(args.lightning, "lightning"),
        aqi=args.aqi,
        note=args.note,
    )
    shown = _reading_row(observation)
    text = (
        f"Observation #{observation['id']} from {observation['source_code']}"
        f" at {observation['observed_at']}: {observation['condition']},"
        f" wind {shown['wind']}, gusts {shown['gust']}, rain {shown['rain']},"
        f" temp {shown['temp']}, lightning {shown['lightning']}."
    )
    if observation["holds_started"]:
        text += f" Holds started: {', '.join(str(h) for h in observation['holds_started'])}."
    return Result(observation, text)


def _observation_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.list_observations(ctx.conn, venue_code=args.venue, source_code=args.source)
    return Result(
        rows,
        table(
            [_reading_row(row) for row in rows],
            [
                ("id", "ID"),
                ("source_code", "Source"),
                ("observed_at", "Observed"),
                ("condition", "Condition"),
                ("wind", "Wind"),
                ("gust", "Gust"),
                ("rain", "Rain"),
                ("temp", "Temp"),
                ("lightning", "Lightning"),
                ("aqi", "AQI"),
            ],
        ),
    )


# --------------------------------------------------------------------- limits


def _limits_set(ctx: Context, args: argparse.Namespace) -> Result:
    limits = weather.set_limits(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        stage_code=args.stage,
        production_code=args.production,
        notes=args.notes,
        max_wind_kph_x10=_x10(args.max_wind, "max_wind"),
        max_gust_kph_x10=_x10(args.max_gust, "max_gust"),
        max_rain_probability_bp=(
            parse_percent_bp(args.max_rain_probability, "max_rain_probability")
            if args.max_rain_probability is not None
            else None
        ),
        max_rain_mm_x10=_x10(args.max_rain, "max_rain"),
        lightning_radius_km_x10=_x10(args.lightning_radius, "lightning_radius"),
        min_temp_c_x10=_x10(args.min_temp, "min_temp"),
        max_temp_c_x10=_x10(args.max_temp, "max_temp"),
        max_aqi=args.max_aqi,
        amber_fraction_bp=(
            parse_percent_bp(args.amber_at, "amber_at") if args.amber_at is not None else None
        ),
        clear_period_minutes=args.clear_period,
    )
    return Result(limits, _limits_text(limits))


def _limits_clear(ctx: Context, args: argparse.Namespace) -> Result:
    limits = weather.clear_limits(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        stage_code=args.stage,
        production_code=args.production,
    )
    return Result(limits, f"Cleared {limits['scope']} weather limits #{limits['id']}.")


def _limits_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.list_limits(ctx.conn)
    shown = []
    for row in rows:
        item = dict(row)
        item["max_wind"] = _shown_x10(row["max_wind_kph_x10"], "km/h")
        item["max_gust"] = _shown_x10(row["max_gust_kph_x10"], "km/h")
        item["lightning_radius"] = _shown_x10(row["lightning_radius_km_x10"], "km")
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("scope", "Scope"),
                ("venue_code", "Venue"),
                ("stage_code", "Stage"),
                ("production_code", "Production"),
                ("max_wind", "Wind"),
                ("max_gust", "Gust"),
                ("lightning_radius", "Lightning"),
                ("clear_period_minutes", "Clear min"),
            ],
        ),
    )


def _limits_show(ctx: Context, args: argparse.Namespace) -> Result:
    limits = weather.limits_for_performance(ctx.conn, args.performance_id)
    return Result(limits, _limits_text(limits))


# ----------------------------------------------------------------- assessment


def _assess(ctx: Context, args: argparse.Namespace) -> Result:
    assessment = weather.record_assessment(
        ctx.conn, ctx.require_actor(), args.performance_id, at=args.at
    )
    return Result(assessment, _assessment_text(assessment))


def _check(ctx: Context, args: argparse.Namespace) -> Result:
    assessment = weather.preview_assessment(ctx.conn, args.performance_id, at=args.at)
    exit_code = 0 if assessment["level"] == "green" else 1
    return Result(assessment, _assessment_text(assessment), exit_code=exit_code)


def _assessment_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.list_assessments(ctx.conn, performance_id=args.performance)
    shown = [dict(row, reasons=len(row["reasons"])) for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("performance_id", "Performance"),
                ("production_code", "Production"),
                ("assessed_at", "Assessed"),
                ("level", "Level"),
                ("reasons", "Reasons"),
                ("lightning_within_radius", "Lightning"),
            ],
        ),
    )


def _exposure(ctx: Context, args: argparse.Namespace) -> Result:
    exposure = weather.refund_exposure(ctx.conn, args.performance_id)
    shown = _money(exposure, "paid_cents", "fee_cents", "exposure_cents", "already_refunded_cents")
    return Result(
        exposure,
        key_values(
            shown,
            [
                ("performance_id", "Performance"),
                ("production_code", "Production"),
                ("starts_at", "Curtain"),
                ("sold_tickets", "Sold"),
                ("held_tickets", "Held"),
                ("orders", "Orders"),
                ("buyers", "Buyers"),
                ("paid_cents", "Paid"),
                ("fee_cents", "Fees"),
                ("exposure_cents", "Refund exposure"),
                ("already_refunded_cents", "Already refunded"),
            ],
        ),
    )


# ------------------------------------------------------------------ decisions


def _decide(ctx: Context, args: argparse.Namespace) -> Result:
    decision = weather.decide(
        ctx.conn,
        ctx.require_actor(),
        args.performance_id,
        decision=args.decision,
        decided_at=args.decided_at,
        decider=args.decider,
        rationale=args.rationale,
        delay_minutes=args.delay_minutes,
        target_venue_code=args.target_venue,
        target_stage_code=args.target_stage,
        override_by=args.override_by,
        override_reason=args.override_reason,
        channels=tuple(args.channel) if args.channel else None,
        assessment_id=args.assessment_id,
    )
    return Result(decision, _decision_text(decision))


def _decision_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.list_decisions(ctx.conn, performance_id=args.performance, decision=args.decision)
    shown = [_money(row, "refund_exposure_cents", "refunded_cents") for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("performance_id", "Performance"),
                ("production_code", "Production"),
                ("decided_at", "Decided"),
                ("decision", "Decision"),
                ("decider", "Decider"),
                ("assessment_level", "Level"),
                ("refund_exposure_cents", "Exposure"),
                ("status", "Status"),
            ],
        ),
    )


def _hold_start(ctx: Context, args: argparse.Namespace) -> Result:
    hold = weather.start_hold(
        ctx.conn,
        ctx.require_actor(),
        args.performance_id,
        started_at=args.started_at,
        kind=args.kind,
        detail=args.detail,
    )
    return Result(hold, _hold_table([hold]))


def _hold_clear(ctx: Context, args: argparse.Namespace) -> Result:
    hold = weather.clear_hold(
        ctx.conn, ctx.require_actor(), args.hold_id, cleared_at=args.cleared_at, note=args.note
    )
    return Result(
        hold,
        f"Hold #{hold['id']} cleared at {hold['cleared_at']}"
        f" after {hold['duration_minutes']} minutes.",
    )


def _hold_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.list_holds(ctx.conn, performance_id=args.performance, status=args.status)
    return Result(rows, _hold_table(rows))


# ------------------------------------------------------------------ proposals


def _proposal_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("performance_id", "Performance"),
            ("production_code", "Production"),
            ("rank", "Rank"),
            ("proposed_starts_at", "Proposed curtain"),
            ("venue_code", "Venue"),
            ("stage_code", "Stage"),
            ("status", "Status"),
        ],
    )


def _propose(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.generate_proposals(
        ctx.conn,
        ctx.require_actor(),
        args.performance_id,
        at=args.at,
        search_days=args.search_days,
        max_results=args.max_results,
    )
    return Result(rows, _proposal_table(rows), exit_code=0 if rows else 1)


def _proposal_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.list_proposals(ctx.conn, performance_id=args.performance, status=args.status)
    return Result(rows, _proposal_table(rows))


def _proposal_accept(ctx: Context, args: argparse.Namespace) -> Result:
    proposal = weather.accept_proposal(
        ctx.conn,
        ctx.require_actor(),
        args.proposal_id,
        decided_at=args.decided_at,
        decider=args.decider,
        rationale=args.rationale,
        channels=tuple(args.channel) if args.channel else None,
    )
    return Result(
        proposal,
        f"Proposal #{proposal['id']} accepted: performance"
        f" #{proposal['performance_id']} moves to {proposal['proposed_starts_at']}"
        f" ({proposal['performance_status']}).\n\n" + _decision_text(proposal["decision"]),
    )


def _proposal_reject(ctx: Context, args: argparse.Namespace) -> Result:
    proposal = weather.reject_proposal(
        ctx.conn,
        ctx.require_actor(),
        args.proposal_id,
        decided_at=args.decided_at,
        decider=args.decider,
        note=args.note,
    )
    return Result(proposal, _proposal_table([proposal]))


# ---------------------------------------------------------------------- tasks


def _task_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.list_tasks(
        ctx.conn,
        performance_id=args.performance,
        status=args.status,
        channel=args.channel,
        overdue_at=args.overdue_at,
    )
    return Result(rows, _task_table(rows))


def _task_settle(ctx: Context, args: argparse.Namespace) -> Result:
    actor = ctx.require_actor()
    if args.action == "complete":
        task = weather.complete_task(ctx.conn, actor, args.task_id, at=args.at, note=args.note)
    else:
        task = weather.waive_task(ctx.conn, actor, args.task_id, at=args.at, note=args.note)
    return Result(
        task,
        f"Task #{task['id']} ({task['channel']}) is {task['status']}"
        + (" (late)." if task["late"] else "."),
    )


# -------------------------------------------------------------------- reports


def _history(ctx: Context, args: argparse.Namespace) -> Result:
    history = weather.performance_history(ctx.conn, args.performance_id)
    performance = history["performance"]
    text = "\n\n".join(
        [
            f"Performance #{performance['id']} {performance['production_code']}"
            f" at {performance['venue_code']}/{performance['stage_code']}"
            f" ({performance['stage_type']}), curtain {performance['starts_at']},"
            f" status {performance['status']}.",
            "Limits:\n" + _limits_text(history["limits"]),
            "Decisions:\n"
            + table(
                [_money(r, "refund_exposure_cents") for r in history["decisions"]],
                [
                    ("id", "ID"),
                    ("decided_at", "Decided"),
                    ("decision", "Decision"),
                    ("decider", "Decider"),
                    ("assessment_level", "Level"),
                    ("refund_exposure_cents", "Exposure"),
                    ("status", "Status"),
                ],
            ),
            "Holds:\n" + _hold_table(history["holds"]),
            "Audience tasks:\n" + _task_table(history["tasks"]),
            "Proposals:\n" + _proposal_table(history["proposals"]),
        ]
    )
    return Result(history, text)


def _decisions_report(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.decision_history(
        ctx.conn, from_at=args.from_at, to_at=args.to_at, decision=args.decision
    )
    shown = [_money(row, "refund_exposure_cents", "refunded_cents") for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("decided_at", "Decided"),
                ("performance_id", "Performance"),
                ("production_code", "Production"),
                ("decision", "Decision"),
                ("decider", "Decider"),
                ("assessment_level", "Level"),
                ("refund_exposure_cents", "Exposure"),
                ("refunded_cents", "Refunded"),
            ],
        ),
    )


def _accuracy(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.forecast_accuracy(
        ctx.conn, venue_code=args.venue, from_at=args.from_at, to_at=args.to_at
    )
    shown = []
    for row in rows:
        item = dict(row)
        item["wind_mae"] = _shown_x10(row["wind_mae_kph_x10"], "km/h")
        item["gust_mae"] = _shown_x10(row["gust_mae_kph_x10"], "km/h")
        item["temp_mae"] = _shown_x10(row["temp_mae_c_x10"], "C")
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("source_code", "Source"),
                ("forecasts", "Forecasts"),
                ("matched", "Matched"),
                ("wind_mae", "Wind MAE"),
                ("gust_mae", "Gust MAE"),
                ("temp_mae", "Temp MAE"),
                ("rain_brier_bp", "Rain Brier bp"),
                ("lightning_hits", "Hits"),
                ("lightning_misses", "Misses"),
                ("lightning_false_alarms", "False alarms"),
            ],
        ),
    )


def _holds_summary(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.holds_summary(ctx.conn, from_at=args.from_at, to_at=args.to_at)
    return Result(
        rows,
        table(
            rows,
            [
                ("performance_id", "Performance"),
                ("production_code", "Production"),
                ("venue_code", "Venue"),
                ("starts_at", "Curtain"),
                ("holds", "Holds"),
                ("active", "Active"),
                ("automatic", "Auto"),
                ("total_minutes", "Total min"),
                ("longest_minutes", "Longest"),
            ],
        ),
    )


def _at_risk(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.upcoming_at_risk(ctx.conn, at=args.at, within_hours=args.within_hours)
    shown = []
    for row in rows:
        item = _money(row, "exposure_cents")
        item["reasons"] = "; ".join(reason["message"] for reason in row["reasons"])
        shown.append(item)
    return Result(
        rows,
        table(
            shown,
            [
                ("performance_id", "Performance"),
                ("production_code", "Production"),
                ("venue_code", "Venue"),
                ("stage_code", "Stage"),
                ("starts_at", "Curtain"),
                ("level", "Level"),
                ("exposure_cents", "Exposure"),
                ("reasons", "Reasons"),
            ],
        ),
    )


def _source_health(ctx: Context, args: argparse.Namespace) -> Result:
    rows = weather.source_health(ctx.conn, at=args.at)
    shown = [dict(row, flags=", ".join(row["flags"]) or "-") for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("source_code", "Source"),
                ("venue_code", "Venue"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("last_checked_at", "Checked"),
                ("latest_forecast_at", "Forecast"),
                ("latest_observation_at", "Observed"),
                ("healthy", "Healthy"),
                ("flags", "Flags"),
            ],
        ),
    )


def _backlog(ctx: Context, args: argparse.Namespace) -> Result:
    backlog = weather.comm_backlog(ctx.conn, at=args.at)
    text = f"Pending tasks: {backlog['pending']}; overdue: {len(backlog['overdue'])}."
    if backlog["overdue"]:
        text += "\n\n" + _task_table(backlog["overdue"])
    return Result(backlog, text)


def register(subparsers: Any) -> None:
    """Register the ``weather`` command group."""
    group = add_group(subparsers, "weather", "Outdoor weather operations")

    source_add = add_command(group, "source-add", "Register a weather source", _source_add)
    source_add.add_argument("code")
    source_add.add_argument("name")
    source_add.add_argument("venue")
    source_add.add_argument("--kind", choices=weather.SOURCE_KINDS, default="station")
    source_add.add_argument("--provider", default="")
    source_add.add_argument("--location", default="")
    source_add.add_argument("--notes", default="")

    source_list = add_command(group, "source-list", "List weather sources", _source_list)
    source_list.add_argument("--venue")
    source_list.add_argument("--status", choices=weather.SOURCE_STATUSES)

    source_show = add_command(group, "source-show", "Show one weather source", _source_show)
    source_show.add_argument("code")

    source_check = add_command(
        group, "source-check", "Check a source (fail = maintenance)", _source_check
    )
    source_check.add_argument("code")
    source_check.add_argument("checked_at")
    source_check.add_argument("outcome", choices=weather.CHECK_OUTCOMES)
    source_check.add_argument("--findings", default="")

    source_checks = add_command(group, "source-checks", "List a source's checks", _source_checks)
    source_checks.add_argument("code")

    source_status = add_command(group, "source-status", "Move a source's status", _source_status)
    source_status.add_argument("code")
    source_status.add_argument("status", choices=weather.SOURCE_STATUSES)
    source_status.add_argument("on")
    source_status.add_argument("--note", default="")

    forecast = add_command(group, "forecast-record", "Record a forecast snapshot", _forecast_record)
    forecast.add_argument("source")
    forecast.add_argument("issued_at")
    forecast.add_argument("valid_from")
    forecast.add_argument("valid_to")
    forecast.add_argument("--condition", choices=weather.CONDITIONS, default="cloudy")
    forecast.add_argument("--wind", default="0")
    forecast.add_argument("--gust", default="0")
    forecast.add_argument("--rain-probability", default="0")
    forecast.add_argument("--rain", default="0")
    forecast.add_argument("--temp-min", default="15")
    forecast.add_argument("--temp-max", default="25")
    forecast.add_argument("--lightning")
    forecast.add_argument("--aqi", type=int)
    forecast.add_argument("--summary", default="")

    forecast_list = add_command(group, "forecast-list", "List forecasts", _forecast_list)
    forecast_list.add_argument("--venue")
    forecast_list.add_argument("--source")
    forecast_list.add_argument("--status", choices=("current", "superseded"))

    observation = add_command(
        group, "observation-record", "Record an observation", _observation_record
    )
    observation.add_argument("source")
    observation.add_argument("observed_at")
    observation.add_argument("--condition", choices=weather.CONDITIONS, default="cloudy")
    observation.add_argument("--wind", default="0")
    observation.add_argument("--gust", default="0")
    observation.add_argument("--rain", default="0")
    observation.add_argument("--temp", default="20")
    observation.add_argument("--lightning")
    observation.add_argument("--aqi", type=int)
    observation.add_argument("--note", default="")

    observation_list = add_command(
        group, "observation-list", "List observations", _observation_list
    )
    observation_list.add_argument("--venue")
    observation_list.add_argument("--source")

    limits_set = add_command(group, "limits-set", "Set weather limits", _limits_set)
    limits_set.add_argument("--venue")
    limits_set.add_argument("--stage")
    limits_set.add_argument("--production")
    limits_set.add_argument("--max-wind")
    limits_set.add_argument("--max-gust")
    limits_set.add_argument("--max-rain-probability")
    limits_set.add_argument("--max-rain")
    limits_set.add_argument("--lightning-radius")
    limits_set.add_argument("--min-temp")
    limits_set.add_argument("--max-temp")
    limits_set.add_argument("--max-aqi", type=int)
    limits_set.add_argument("--amber-at")
    limits_set.add_argument("--clear-period", type=int)
    limits_set.add_argument("--notes", default="")

    limits_clear = add_command(group, "limits-clear", "Clear weather limits", _limits_clear)
    limits_clear.add_argument("--venue")
    limits_clear.add_argument("--stage")
    limits_clear.add_argument("--production")

    add_command(group, "limits-list", "List explicit weather limits", _limits_list)

    limits_show = add_command(
        group, "limits-show", "Effective limits for a performance", _limits_show
    )
    limits_show.add_argument("performance_id", type=int)

    assess = add_command(group, "assess", "Assess and record the verdict", _assess)
    assess.add_argument("performance_id", type=int)
    assess.add_argument("at")

    check = add_command(group, "check", "Preview the verdict (exit 1 unless green)", _check)
    check.add_argument("performance_id", type=int)
    check.add_argument("at")

    assessment_list = add_command(
        group, "assessment-list", "List recorded assessments", _assessment_list
    )
    assessment_list.add_argument("--performance", type=int)

    exposure = add_command(group, "exposure", "Refund exposure if cancelled", _exposure)
    exposure.add_argument("performance_id", type=int)

    decide = add_command(group, "decide", "Record and enact a weather decision", _decide)
    decide.add_argument("performance_id", type=int)
    decide.add_argument(
        "decision",
        choices=tuple(d for d in weather.DECISIONS if d != "reschedule"),
    )
    decide.add_argument("decided_at")
    decide.add_argument("--decider", required=True)
    decide.add_argument("--rationale", required=True)
    decide.add_argument("--delay-minutes", type=int, default=0)
    decide.add_argument("--target-venue")
    decide.add_argument("--target-stage")
    decide.add_argument("--override-by", default="")
    decide.add_argument("--override-reason", default="")
    decide.add_argument("--channel", action="append", choices=weather.CHANNELS)
    decide.add_argument("--assessment-id", type=int)

    decision_list = add_command(group, "decision-list", "List weather decisions", _decision_list)
    decision_list.add_argument("--performance", type=int)
    decision_list.add_argument("--decision", choices=weather.DECISIONS)

    hold_start = add_command(group, "hold-start", "Put a performance on hold", _hold_start)
    hold_start.add_argument("performance_id", type=int)
    hold_start.add_argument("started_at")
    hold_start.add_argument("--kind", choices=weather.HOLD_KINDS, default="lightning")
    hold_start.add_argument("--detail", required=True)

    hold_clear = add_command(group, "hold-clear", "All-clear a hold", _hold_clear)
    hold_clear.add_argument("hold_id", type=int)
    hold_clear.add_argument("cleared_at")
    hold_clear.add_argument("--note", required=True)

    hold_list = add_command(group, "hold-list", "List weather holds", _hold_list)
    hold_list.add_argument("--performance", type=int)
    hold_list.add_argument("--status", choices=("active", "cleared"))

    propose = add_command(
        group, "propose", "Propose reschedule slots for a postponed show", _propose
    )
    propose.add_argument("performance_id", type=int)
    propose.add_argument("at")
    propose.add_argument("--search-days", type=int, default=14)
    propose.add_argument("--max-results", type=int, default=5)

    proposal_list = add_command(group, "proposal-list", "List proposals", _proposal_list)
    proposal_list.add_argument("--performance", type=int)
    proposal_list.add_argument("--status", choices=weather.PROPOSAL_STATUSES)

    proposal_accept = add_command(
        group, "proposal-accept", "Accept a reschedule proposal", _proposal_accept
    )
    proposal_accept.add_argument("proposal_id", type=int)
    proposal_accept.add_argument("decided_at")
    proposal_accept.add_argument("--decider", required=True)
    proposal_accept.add_argument("--rationale", required=True)
    proposal_accept.add_argument("--channel", action="append", choices=weather.CHANNELS)

    proposal_reject = add_command(
        group, "proposal-reject", "Reject a reschedule proposal", _proposal_reject
    )
    proposal_reject.add_argument("proposal_id", type=int)
    proposal_reject.add_argument("decided_at")
    proposal_reject.add_argument("--decider", required=True)
    proposal_reject.add_argument("--note", required=True)

    task_list = add_command(group, "task-list", "List audience tasks", _task_list)
    task_list.add_argument("--performance", type=int)
    task_list.add_argument("--status", choices=weather.TASK_STATUSES)
    task_list.add_argument("--channel", choices=weather.CHANNELS)
    task_list.add_argument("--overdue-at")

    for action, help_text in (
        ("task-complete", "Mark an audience task done"),
        ("task-waive", "Waive an audience task"),
    ):
        command = add_command(group, action, help_text, _task_settle)
        command.add_argument("task_id", type=int)
        command.add_argument("at")
        command.add_argument("--note", required=True)
        command.set_defaults(action=action.removeprefix("task-"))

    history = add_command(group, "history", "Weather history of a performance", _history)
    history.add_argument("performance_id", type=int)

    decisions = add_command(group, "decisions", "Decision history report", _decisions_report)
    decisions.add_argument("--from", dest="from_at")
    decisions.add_argument("--to", dest="to_at")
    decisions.add_argument("--decision", choices=weather.DECISIONS)

    accuracy = add_command(group, "accuracy", "Forecast accuracy report", _accuracy)
    accuracy.add_argument("--venue")
    accuracy.add_argument("--from", dest="from_at")
    accuracy.add_argument("--to", dest="to_at")

    holds = add_command(group, "holds-summary", "Hold durations report", _holds_summary)
    holds.add_argument("--from", dest="from_at")
    holds.add_argument("--to", dest="to_at")

    at_risk = add_command(group, "at-risk", "Upcoming at-risk performances", _at_risk)
    at_risk.add_argument("at")
    at_risk.add_argument("--within-hours", type=int, default=72)

    health = add_command(group, "source-health", "Source freshness report", _source_health)
    health.add_argument("at")

    backlog = add_command(group, "backlog", "Overdue audience tasks", _backlog)
    backlog.add_argument("at")
