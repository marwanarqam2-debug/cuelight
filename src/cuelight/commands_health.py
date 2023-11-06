"""CLI commands for company health."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import health
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _practitioner_table(rows: list[dict[str, Any]]) -> str:
    shown = [{**row, "fee": format_cents(int(row["session_fee_cents"]))} for row in rows]
    return table(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("fee", "Session fee"),
            ("session_minutes", "Minutes"),
            ("booked_count", "Booked"),
            ("attended_count", "Attended"),
            ("status", "Status"),
        ],
    )


def _episode_text(episode: dict[str, Any]) -> str:
    return key_values(
        episode,
        [
            ("id", "Episode"),
            ("person_code", "Person"),
            ("kind", "Kind"),
            ("body_area", "Body area"),
            ("description", "Description"),
            ("fitness", "Fitness"),
            ("status", "Status"),
            ("production_code", "Production"),
            ("started_on", "Started"),
            ("expected_return_on", "Expected return"),
            ("cleared_on", "Cleared"),
            ("attended_count", "Attended sessions"),
            ("booked_count", "Booked sessions"),
        ],
    )


def _episode_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("person_code", "Person"),
            ("kind", "Kind"),
            ("body_area", "Area"),
            ("fitness", "Fitness"),
            ("status", "Status"),
            ("production_code", "Production"),
            ("started_on", "Started"),
            ("expected_return_on", "Return"),
        ],
    )


def _appointment_text(appointment: dict[str, Any]) -> str:
    shown = dict(appointment)
    shown["fee"] = format_cents(int(appointment["fee_cents"]))
    shown["charge"] = format_cents(int(appointment["charge_cents"]))
    shown["owed"] = format_cents(int(appointment["owed_cents"]))
    return key_values(
        shown,
        [
            ("id", "Appointment"),
            ("practitioner_code", "Practitioner"),
            ("person_code", "Person"),
            ("episode_id", "Episode"),
            ("starts_at", "Starts"),
            ("minutes", "Minutes"),
            ("status", "Status"),
            ("fee", "Fee"),
            ("charge", "Charge"),
            ("invoiced_on", "Invoiced"),
            ("owed", "Owed"),
        ],
    )


def _appointment_table(rows: list[dict[str, Any]]) -> str:
    shown = [{**row, "charge": format_cents(int(row["charge_cents"]))} for row in rows]
    return table(
        shown,
        [
            ("id", "ID"),
            ("starts_at", "Starts"),
            ("practitioner_code", "Practitioner"),
            ("person_code", "Person"),
            ("episode_id", "Episode"),
            ("minutes", "Min"),
            ("status", "Status"),
            ("charge", "Charge"),
        ],
    )


def _practitioner_add(ctx: Context, args: argparse.Namespace) -> Result:
    practitioner = health.add_practitioner(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        email=args.email,
        session_fee_cents=parse_cents(args.fee, "fee"),
        session_minutes=args.minutes,
    )
    return Result(practitioner, _practitioner_table([practitioner]))


def _practitioner_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = health.list_practitioners(ctx.conn, kind=args.kind, status=args.status)
    return Result(rows, _practitioner_table(rows))


def _practitioner_status(ctx: Context, args: argparse.Namespace) -> Result:
    practitioner = health.set_practitioner_status(
        ctx.conn, ctx.require_actor(), args.code, args.status
    )
    return Result(
        practitioner,
        f"Practitioner {practitioner['code']} is now {practitioner['status']}.",
    )


def _episode_add(ctx: Context, args: argparse.Namespace) -> Result:
    episode = health.add_episode(
        ctx.conn,
        ctx.require_actor(),
        person_code=args.person,
        kind=args.kind,
        description=args.description,
        started_on=args.started_on,
        body_area=args.body_area,
        fitness=args.fitness,
        production_code=args.production,
        expected_return_on=args.expected_return,
    )
    return Result(episode, _episode_text(episode))


def _episode_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = health.list_episodes(
        ctx.conn,
        person_code=args.person,
        status=args.status,
        fitness=args.fitness,
        production_code=args.production,
    )
    return Result(rows, _episode_table(rows))


def _episode_show(ctx: Context, args: argparse.Namespace) -> Result:
    episode = health.get_episode(ctx.conn, args.id)
    return Result(episode, _episode_text(episode))


def _episode_fitness(ctx: Context, args: argparse.Namespace) -> Result:
    episode = health.set_fitness(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        fitness=args.fitness,
        note=args.note,
        expected_return_on=args.expected_return,
    )
    return Result(episode, _episode_text(episode))


def _episode_clear(ctx: Context, args: argparse.Namespace) -> Result:
    episode = health.clear_episode(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        cleared_on=args.cleared_on,
        note=args.note,
    )
    return Result(episode, _episode_text(episode))


def _episode_close(ctx: Context, args: argparse.Namespace) -> Result:
    episode = health.close_episode(ctx.conn, ctx.require_actor(), args.id)
    return Result(episode, _episode_text(episode))


def _appointment_book(ctx: Context, args: argparse.Namespace) -> Result:
    appointment = health.book_appointment(
        ctx.conn,
        ctx.require_actor(),
        practitioner_code=args.practitioner,
        person_code=args.person,
        starts_at=args.starts_at,
        minutes=args.minutes,
        episode_id=args.episode,
        fee_cents=parse_cents(args.fee, "fee") if args.fee is not None else None,
    )
    return Result(appointment, _appointment_text(appointment))


def _appointment_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = health.list_appointments(
        ctx.conn,
        practitioner_code=args.practitioner,
        person_code=args.person,
        episode_id=args.episode,
        status=args.status,
        since=args.since,
        until=args.until,
    )
    return Result(rows, _appointment_table(rows))


def _appointment_attend(ctx: Context, args: argparse.Namespace) -> Result:
    appointment = health.attend_appointment(ctx.conn, ctx.require_actor(), args.id)
    return Result(appointment, _appointment_text(appointment))


def _appointment_no_show(ctx: Context, args: argparse.Namespace) -> Result:
    appointment = health.no_show_appointment(ctx.conn, ctx.require_actor(), args.id)
    return Result(appointment, _appointment_text(appointment))


def _appointment_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    appointment = health.cancel_appointment(
        ctx.conn, ctx.require_actor(), args.id, cancelled_at=args.cancelled_at
    )
    return Result(appointment, _appointment_text(appointment))


def _appointment_invoice(ctx: Context, args: argparse.Namespace) -> Result:
    appointment = health.invoice_appointment(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        invoiced_on=args.invoiced_on,
        reference=args.reference,
    )
    return Result(appointment, _appointment_text(appointment))


def _appointment_pay(ctx: Context, args: argparse.Namespace) -> Result:
    appointment = health.pay_appointment(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
    )
    return Result(appointment, _appointment_text(appointment))


def _fitness(ctx: Context, args: argparse.Namespace) -> Result:
    report = health.fitness_report(ctx.conn, on=args.on)
    lines = [f"Company fitness on {report['on']}:"]
    lines.append(f"Unfit: {len(report['unfit'])}")
    if report["unfit"]:
        lines.append(_episode_table(report["unfit"]))
    lines.append(f"Modified duties: {len(report['modified'])}")
    if report["modified"]:
        lines.append(_episode_table(report["modified"]))
    return Result(report, "\n".join(lines))


def _practitioners_report(ctx: Context, args: argparse.Namespace) -> Result:
    rows = health.practitioner_report(ctx.conn)
    shown = [
        {
            **row,
            "charged": format_cents(int(row["charged_cents"])),
            "invoiced": format_cents(int(row["invoiced_cents"])),
        }
        for row in rows
    ]
    return Result(
        rows,
        table(
            shown,
            [
                ("practitioner_code", "Practitioner"),
                ("kind", "Kind"),
                ("booked", "Booked"),
                ("attended", "Attended"),
                ("no_shows", "No-shows"),
                ("no_show_pct", "No-show %"),
                ("charged", "Charged"),
                ("invoiced", "Invoiced"),
            ],
        ),
    )


def _production_cost(ctx: Context, args: argparse.Namespace) -> Result:
    report = health.production_cost_report(ctx.conn, args.production)
    text = (
        f"Treatment for {report['production_code']} ({report['title']}):"
        f" {report['episodes']} episode(s), {report['appointments']}"
        f" appointment(s), charged {format_cents(int(report['charged_cents']))}"
        f" (attended {format_cents(int(report['attended_cents']))})."
    )
    return Result(report, text)


def _long_episodes(ctx: Context, args: argparse.Namespace) -> Result:
    rows = health.long_episodes_report(ctx.conn, on=args.on, min_days=args.min_days)
    return Result(rows, _episode_table(rows))


def _outstanding(ctx: Context, args: argparse.Namespace) -> Result:
    report = health.outstanding_report(ctx.conn)
    text = "\n".join(
        [
            f"Charged, uninvoiced: {format_cents(int(report['uninvoiced_cents']))}",
            f"Invoiced: {format_cents(int(report['invoiced_cents']))}",
            f"Paid: {format_cents(int(report['paid_cents']))}",
            f"Outstanding: {format_cents(int(report['outstanding_cents']))}",
        ]
    )
    return Result(report, text)


def register(subparsers: Any) -> None:
    """Register the ``health`` command group."""
    group = add_group(subparsers, "health", "Company health and practitioners")

    add = add_command(group, "practitioner-add", "Register a practitioner", _practitioner_add)
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("kind", choices=health.PRACTITIONER_KINDS)
    add.add_argument("email")
    add.add_argument("--fee", default="0")
    add.add_argument("--minutes", type=int, default=45)

    listing = add_command(group, "practitioner-list", "List practitioners", _practitioner_list)
    listing.add_argument("--kind", choices=health.PRACTITIONER_KINDS)
    listing.add_argument("--status", choices=("active", "inactive"))

    status = add_command(group, "practitioner-status", "Activate/deactivate", _practitioner_status)
    status.add_argument("code")
    status.add_argument("status", choices=("active", "inactive"))

    episode_add = add_command(group, "episode-add", "Open a health episode", _episode_add)
    episode_add.add_argument("person")
    episode_add.add_argument("kind", choices=health.EPISODE_KINDS)
    episode_add.add_argument("description")
    episode_add.add_argument("started_on")
    episode_add.add_argument("--body-area", default="")
    episode_add.add_argument("--fitness", choices=health.FITNESS_STATES, default="modified")
    episode_add.add_argument("--production")
    episode_add.add_argument("--expected-return")

    episode_list = add_command(group, "episode-list", "List episodes", _episode_list)
    episode_list.add_argument("--person")
    episode_list.add_argument("--status", choices=health.EPISODE_STATUSES)
    episode_list.add_argument("--fitness", choices=health.FITNESS_STATES)
    episode_list.add_argument("--production")

    episode_show = add_command(group, "episode-show", "Show one episode", _episode_show)
    episode_show.add_argument("id", type=int)

    fitness = add_command(group, "episode-fitness", "Record a fitness change", _episode_fitness)
    fitness.add_argument("id", type=int)
    fitness.add_argument("fitness", choices=health.FITNESS_STATES)
    fitness.add_argument("--note", default="")
    fitness.add_argument("--expected-return")

    clear = add_command(group, "episode-clear", "Clear back to full duties", _episode_clear)
    clear.add_argument("id", type=int)
    clear.add_argument("cleared_on")
    clear.add_argument("--note", required=True)

    close = add_command(group, "episode-close", "Close a cleared episode", _episode_close)
    close.add_argument("id", type=int)

    book = add_command(group, "appointment-book", "Book an appointment", _appointment_book)
    book.add_argument("practitioner")
    book.add_argument("person")
    book.add_argument("starts_at")
    book.add_argument("--minutes", type=int)
    book.add_argument("--episode", type=int)
    book.add_argument("--fee")

    appointments = add_command(group, "appointment-list", "List appointments", _appointment_list)
    appointments.add_argument("--practitioner")
    appointments.add_argument("--person")
    appointments.add_argument("--episode", type=int)
    appointments.add_argument("--status", choices=health.APPOINTMENT_STATUSES)
    appointments.add_argument("--since")
    appointments.add_argument("--until")

    for name, help_text, handler in (
        ("appointment-attend", "Mark attended", _appointment_attend),
        ("appointment-no-show", "Mark no-show", _appointment_no_show),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("id", type=int)

    cancel = add_command(group, "appointment-cancel", "Cancel an appointment", _appointment_cancel)
    cancel.add_argument("id", type=int)
    cancel.add_argument("cancelled_at")

    invoice = add_command(
        group, "appointment-invoice", "Invoice a charged appointment", _appointment_invoice
    )
    invoice.add_argument("id", type=int)
    invoice.add_argument("invoiced_on")
    invoice.add_argument("reference")

    pay = add_command(group, "appointment-pay", "Pay an invoiced appointment", _appointment_pay)
    pay.add_argument("id", type=int)
    pay.add_argument("amount")
    pay.add_argument("paid_on")
    pay.add_argument("--reference", default="")

    fitness_report = add_command(group, "fitness", "Who is unfit/modified on a date", _fitness)
    fitness_report.add_argument("on")

    add_command(group, "practitioners", "Practitioner workload report", _practitioners_report)

    production = add_command(
        group, "production-cost", "Treatment cost per production", _production_cost
    )
    production.add_argument("production")

    long_episodes = add_command(
        group, "long-episodes", "Long-running live episodes", _long_episodes
    )
    long_episodes.add_argument("on")
    long_episodes.add_argument("--min-days", type=int, default=28)

    add_command(group, "outstanding", "Uninvoiced/outstanding treatment money", _outstanding)
