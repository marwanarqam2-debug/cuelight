"""CLI commands for people, contracts, casting and availability."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import people
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _person_text(p: dict[str, Any]) -> str:
    shown = dict(p)
    shown["disciplines"] = ", ".join(p["disciplines"])
    shown["union_member"] = "yes" if p["union_member"] else "no"
    return key_values(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("email", "Email"),
            ("phone", "Phone"),
            ("disciplines", "Disciplines"),
            ("union_member", "Union"),
            ("agent_name", "Agent"),
            ("status", "Status"),
        ],
    )


def _contract_text(c: dict[str, Any]) -> str:
    shown = dict(c)
    shown["weekly_fee"] = format_cents(int(c["weekly_fee_cents"]))
    shown["per_performance"] = format_cents(int(c["per_performance_cents"]))
    shown["exclusive"] = "yes" if c["exclusive"] else "no"
    return key_values(
        shown,
        [
            ("id", "Contract"),
            ("person_code", "Person"),
            ("production_code", "Production"),
            ("engagement", "Engagement"),
            ("job_title", "Job title"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("weekly_fee", "Weekly fee"),
            ("per_performance", "Per performance"),
            ("exclusive", "Exclusive"),
            ("status", "Status"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register ``person``, ``contract``, ``casting`` and ``availability``."""
    person = add_group(subparsers, "person", "Company roster")
    add = add_command(person, "add", "Add a person", _person_add)
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("email")
    add.add_argument("--phone", default="")
    add.add_argument("--discipline", action="append", default=[], choices=people.DISCIPLINES)
    add.add_argument("--union", action="store_true")
    add.add_argument("--agent-name", default="")
    add.add_argument("--agent-email", default="")
    listing = add_command(person, "list", "List people", _person_list)
    listing.add_argument("--discipline", choices=people.DISCIPLINES)
    show = add_command(person, "show", "Show one person", _person_show)
    show.add_argument("code")
    status = add_command(person, "status", "Activate/deactivate", _person_status)
    status.add_argument("code")
    status.add_argument("status", choices=("active", "inactive"))

    contract = add_group(subparsers, "contract", "Engagement contracts")
    add = add_command(contract, "add", "Draft a contract", _contract_add)
    add.add_argument("person")
    add.add_argument("production")
    add.add_argument("engagement", choices=people.ENGAGEMENTS)
    add.add_argument("starts_on")
    add.add_argument("ends_on")
    add.add_argument("--job-title", default="")
    add.add_argument("--weekly-fee", default="0")
    add.add_argument("--per-performance-fee", default="0")
    add.add_argument("--exclusive", action="store_true")
    listing = add_command(contract, "list", "List contracts", _contract_list)
    listing.add_argument("--person")
    listing.add_argument("--production")
    listing.add_argument("--status", choices=people.CONTRACT_STATUSES)
    status = add_command(contract, "status", "Move a contract", _contract_status)
    status.add_argument("id", type=int)
    status.add_argument("status", choices=people.CONTRACT_STATUSES)
    estimate = add_command(contract, "estimate", "Estimate contract cost", _contract_estimate)
    estimate.add_argument("id", type=int)
    estimate.add_argument("--performances", type=int, default=0)

    casting = add_group(subparsers, "casting", "Casting offers and cast list")
    offer = add_command(casting, "offer", "Offer a role", _casting_offer)
    offer.add_argument("production")
    offer.add_argument("role")
    offer.add_argument("person")
    offer.add_argument("--kind", default="principal", choices=people.CASTING_KINDS)
    status = add_command(casting, "status", "Confirm/decline/withdraw", _casting_status)
    status.add_argument("id", type=int)
    status.add_argument("status", choices=people.CASTING_STATUSES)
    listing = add_command(casting, "list", "Cast list with gaps", _casting_list)
    listing.add_argument("production")

    availability = add_group(subparsers, "availability", "Unavailability")
    add = add_command(availability, "add", "Record unavailable dates", _availability_add)
    add.add_argument("person")
    add.add_argument("starts_on")
    add.add_argument("ends_on")
    add.add_argument("--reason", default="")
    listing = add_command(availability, "list", "List unavailable dates", _availability_list)
    listing.add_argument("person")
    check = add_command(availability, "check", "Check a date range", _availability_check)
    check.add_argument("person")
    check.add_argument("starts_on")
    check.add_argument("ends_on")


def _person_add(ctx: Context, args: argparse.Namespace) -> Result:
    person = people.add_person(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        email=args.email,
        phone=args.phone,
        disciplines=tuple(args.discipline),
        union_member=args.union,
        agent_name=args.agent_name,
        agent_email=args.agent_email,
    )
    return Result(person, _person_text(person))


def _person_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = people.list_people(ctx.conn, discipline=args.discipline)
    for row in rows:
        row["discipline_list"] = ",".join(row["disciplines"])
    text = table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("email", "Email"),
            ("discipline_list", "Disciplines"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _person_show(ctx: Context, args: argparse.Namespace) -> Result:
    person = people.get_person(ctx.conn, args.code)
    return Result(person, _person_text(person))


def _person_status(ctx: Context, args: argparse.Namespace) -> Result:
    person = people.set_person_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(person, _person_text(person))


def _contract_add(ctx: Context, args: argparse.Namespace) -> Result:
    contract = people.add_contract(
        ctx.conn,
        ctx.require_actor(),
        person_code=args.person,
        production_code=args.production,
        engagement=args.engagement,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        job_title=args.job_title,
        weekly_fee_cents=parse_cents(args.weekly_fee, "weekly_fee"),
        per_performance_cents=parse_cents(args.per_performance_fee, "per_performance_fee"),
        exclusive=args.exclusive,
    )
    return Result(contract, _contract_text(contract))


def _contract_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = people.list_contracts(
        ctx.conn,
        person_code=args.person,
        production_code=args.production,
        status=args.status,
    )
    for row in rows:
        row["weekly"] = format_cents(int(row["weekly_fee_cents"]))
    text = table(
        rows,
        [
            ("id", "ID"),
            ("person_code", "Person"),
            ("production_code", "Production"),
            ("engagement", "Engagement"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("weekly", "Weekly"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _contract_status(ctx: Context, args: argparse.Namespace) -> Result:
    contract = people.set_contract_status(ctx.conn, ctx.require_actor(), args.id, args.status)
    return Result(contract, _contract_text(contract))


def _contract_estimate(ctx: Context, args: argparse.Namespace) -> Result:
    rows = people.list_contracts(ctx.conn)
    match = [r for r in rows if r["id"] == args.id]
    if not match:
        from cuelight.errors import NotFoundError

        raise NotFoundError(f"contract #{args.id} not found", code="contract_not_found")
    estimate = people.contract_cost_estimate(match[0], args.performances)
    shown = dict(estimate)
    shown["weekly_total"] = format_cents(int(estimate["weekly_total_cents"]))
    shown["performance_total"] = format_cents(int(estimate["performance_total_cents"]))
    shown["total"] = format_cents(int(estimate["total_cents"]))
    text = key_values(
        shown,
        [
            ("contract_id", "Contract"),
            ("days", "Days"),
            ("weeks", "Weeks"),
            ("performances", "Performances"),
            ("weekly_total", "Weekly total"),
            ("performance_total", "Performance total"),
            ("total", "Total"),
        ],
    )
    return Result(estimate, text)


def _casting_offer(ctx: Context, args: argparse.Namespace) -> Result:
    casting = people.offer_casting(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        role_code=args.role,
        person_code=args.person,
        kind=args.kind,
    )
    return Result(
        casting,
        f"Casting #{casting['id']}: {casting['person_code']} offered "
        f"{casting['role_code']} ({casting['kind']}).",
    )


def _casting_status(ctx: Context, args: argparse.Namespace) -> Result:
    casting = people.set_casting_status(ctx.conn, ctx.require_actor(), args.id, args.status)
    return Result(
        casting,
        f"Casting #{casting['id']} ({casting['person_code']} as "
        f"{casting['role_code']}) is now {casting['status']}.",
    )


def _casting_list(ctx: Context, args: argparse.Namespace) -> Result:
    cast = people.cast_list(ctx.conn, args.production)
    lines = [f"Cast list: {cast['production_code']}"]
    for entry in cast["roles"]:
        lines.append(f"{entry['role_code']} ({entry['role_name']})")
        if not entry["casting"]:
            lines.append("  (unfilled)")
        for item in entry["casting"]:
            lines.append(
                f"  {item['kind']}: {item['person_name']} "
                f"[{item['person_code']}] - {item['status']}"
            )
    if cast["gaps"]:
        lines.append("Gaps:")
        for gap in cast["gaps"]:
            lines.append(f"  {gap['role_code']}: {gap['gap']}")
    else:
        lines.append("No coverage gaps.")
    return Result(cast, "\n".join(lines))


def _availability_add(ctx: Context, args: argparse.Namespace) -> Result:
    entry = people.add_unavailability(
        ctx.conn,
        ctx.require_actor(),
        person_code=args.person,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        reason=args.reason,
    )
    return Result(
        entry,
        f"{entry['person_code']} unavailable {entry['starts_on']} " f"to {entry['ends_on']}.",
    )


def _availability_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = people.list_unavailability(ctx.conn, args.person)
    text = table(rows, [("starts_on", "From"), ("ends_on", "To"), ("reason", "Reason")])
    return Result(rows, text)


def _availability_check(ctx: Context, args: argparse.Namespace) -> Result:
    rows = people.availability_conflicts(ctx.conn, args.person, args.starts_on, args.ends_on)
    if rows:
        text = table(rows, [("starts_on", "From"), ("ends_on", "To"), ("reason", "Reason")])
        return Result({"conflicts": rows}, f"Conflicts:\n{text}", exit_code=1)
    return Result({"conflicts": []}, "No conflicts: person is available.")
