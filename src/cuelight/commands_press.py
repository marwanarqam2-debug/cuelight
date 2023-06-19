"""CLI commands for press, reviews and pull quotes."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import press
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import key_values, table


def _stars(value: Any) -> str:
    return "-" if value is None else f"{float(value):.1f} stars"


def _outlet_text(outlet: dict[str, Any]) -> str:
    return key_values(
        outlet,
        [
            ("code", "Outlet"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("reach_tier", "Reach"),
            ("website", "Website"),
            ("status", "Status"),
            ("active_contacts", "Active contacts"),
            ("reviews", "Reviews"),
            ("embargo_breaches", "Embargo breaches"),
        ],
    )


def _contact_text(contact: dict[str, Any]) -> str:
    return key_values(
        contact,
        [
            ("code", "Contact"),
            ("name", "Name"),
            ("outlet_code", "Outlet"),
            ("role", "Role"),
            ("email", "Email"),
            ("status", "Status"),
            ("attended", "Attended"),
            ("no_shows", "No-shows"),
        ],
    )


def _allocation_text(allocation: dict[str, Any]) -> str:
    return key_values(
        allocation,
        [
            ("performance_id", "Performance"),
            ("production_code", "Production"),
            ("curtain", "Curtain"),
            ("performance_kind", "Kind"),
            ("seat_cap", "Press seat cap"),
            ("seats_committed", "Seats committed"),
            ("seats_remaining", "Seats remaining"),
            ("rsvp_deadline", "RSVP deadline"),
            ("embargo_until", "Embargo until"),
        ],
    )


def _invitation_text(invitation: dict[str, Any]) -> str:
    return key_values(
        invitation,
        [
            ("id", "Invitation"),
            ("contact_code", "Contact"),
            ("contact_name", "Name"),
            ("outlet_code", "Outlet"),
            ("production_code", "Production"),
            ("curtain", "Curtain"),
            ("seats", "Seats"),
            ("status", "Status"),
            ("invited_at", "Invited"),
            ("responded_at", "Responded"),
            ("attended_at", "Attended"),
            ("ticket_reference", "Ticket ref"),
            ("embargo_until", "Embargo until"),
            ("review_id", "Review"),
        ],
    )


def _review_text(review: dict[str, Any]) -> str:
    shown = dict(review)
    shown["stars_text"] = _stars(review["stars"])
    shown["breach_text"] = "yes" if review["embargo_breached"] else "no"
    return key_values(
        shown,
        [
            ("id", "Review"),
            ("production_code", "Production"),
            ("outlet_code", "Outlet"),
            ("contact_name", "Critic"),
            ("verdict", "Verdict"),
            ("stars_text", "Rating"),
            ("headline", "Headline"),
            ("url", "URL"),
            ("published_at", "Published"),
            ("embargo_until", "Embargo until"),
            ("breach_text", "Embargo breached"),
            ("status", "Status"),
            ("live_quotes", "Live quotes"),
        ],
    )


def _quote_text(quote: dict[str, Any]) -> str:
    shown = dict(quote)
    shown["stars_text"] = _stars(quote["stars"])
    return key_values(
        shown,
        [
            ("id", "Quote"),
            ("quote", "Text"),
            ("attribution", "Attribution"),
            ("production_code", "Production"),
            ("verdict", "Verdict"),
            ("stars_text", "Rating"),
            ("status", "Status"),
            ("approved_by", "Approved by"),
            ("approved_at", "Approved at"),
            ("used_in", "Used in"),
        ],
    )


def _outlet_add(ctx: Context, args: argparse.Namespace) -> Result:
    outlet = press.add_outlet(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        reach_tier=args.reach,
        website=args.website,
    )
    return Result(outlet, _outlet_text(outlet))


def _outlet_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = press.list_outlets(ctx.conn, kind=args.kind, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Outlet"),
                ("name", "Name"),
                ("kind", "Kind"),
                ("reach_tier", "Reach"),
                ("status", "Status"),
                ("reviews", "Reviews"),
                ("embargo_breaches", "Breaches"),
            ],
        ),
    )


def _outlet_status(status: str) -> Any:
    def handler(ctx: Context, args: argparse.Namespace) -> Result:
        outlet = press.set_outlet_status(ctx.conn, ctx.require_actor(), args.code, status=status)
        return Result(outlet, _outlet_text(outlet))

    return handler


def _contact_add(ctx: Context, args: argparse.Namespace) -> Result:
    contact = press.add_contact(
        ctx.conn,
        ctx.require_actor(),
        outlet_code=args.outlet,
        code=args.code,
        name=args.name,
        email=args.email,
        role=args.role,
    )
    return Result(contact, _contact_text(contact))


def _contact_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = press.list_contacts(ctx.conn, outlet_code=args.outlet, role=args.role)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Contact"),
                ("name", "Name"),
                ("outlet_code", "Outlet"),
                ("role", "Role"),
                ("status", "Status"),
                ("attended", "Attended"),
                ("no_shows", "No-shows"),
            ],
        ),
    )


def _contact_status(status: str) -> Any:
    def handler(ctx: Context, args: argparse.Namespace) -> Result:
        contact = press.set_contact_status(ctx.conn, ctx.require_actor(), args.code, status=status)
        return Result(contact, _contact_text(contact))

    return handler


def _allocation_set(ctx: Context, args: argparse.Namespace) -> Result:
    allocation = press.set_allocation(
        ctx.conn,
        ctx.require_actor(),
        args.performance,
        seat_cap=args.seat_cap,
        rsvp_deadline=args.rsvp_deadline,
        embargo_until=args.embargo_until,
        notes=args.notes,
    )
    return Result(allocation, _allocation_text(allocation))


def _allocation_show(ctx: Context, args: argparse.Namespace) -> Result:
    allocation = press.get_allocation(ctx.conn, args.performance)
    return Result(allocation, _allocation_text(allocation))


def _invite(ctx: Context, args: argparse.Namespace) -> Result:
    invitation = press.invite(
        ctx.conn,
        ctx.require_actor(),
        args.performance,
        contact_code=args.contact,
        seats=args.seats,
        invited_at=args.invited_at,
        ticket_reference=args.ticket_ref,
        notes=args.notes,
    )
    return Result(invitation, _invitation_text(invitation))


def _invitation_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = press.list_invitations(
        ctx.conn,
        performance_id=args.performance,
        production_code=args.production,
        contact_code=args.contact,
        status=args.status,
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Invite"),
                ("contact_code", "Contact"),
                ("outlet_code", "Outlet"),
                ("production_code", "Production"),
                ("curtain", "Curtain"),
                ("seats", "Seats"),
                ("status", "Status"),
            ],
        ),
    )


def _invitation_show(ctx: Context, args: argparse.Namespace) -> Result:
    invitation = press.get_invitation(ctx.conn, args.invitation)
    return Result(invitation, _invitation_text(invitation))


def _rsvp(accepted: bool) -> Any:
    def handler(ctx: Context, args: argparse.Namespace) -> Result:
        invitation = press.respond_invitation(
            ctx.conn,
            ctx.require_actor(),
            args.invitation,
            accepted=accepted,
            at=args.at,
            allow_late=getattr(args, "allow_late", False),
        )
        return Result(invitation, _invitation_text(invitation))

    return handler


def _attend(ctx: Context, args: argparse.Namespace) -> Result:
    invitation = press.attend_invitation(ctx.conn, ctx.require_actor(), args.invitation, at=args.at)
    return Result(invitation, _invitation_text(invitation))


def _no_show(ctx: Context, args: argparse.Namespace) -> Result:
    invitation = press.no_show_invitation(
        ctx.conn, ctx.require_actor(), args.invitation, at=args.at
    )
    return Result(invitation, _invitation_text(invitation))


def _invite_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    invitation = press.cancel_invitation(ctx.conn, ctx.require_actor(), args.invitation, at=args.at)
    return Result(invitation, _invitation_text(invitation))


def _chase(ctx: Context, args: argparse.Namespace) -> Result:
    rows = press.chase_list(ctx.conn, now=args.now)
    text = table(
        rows,
        [
            ("id", "Invite"),
            ("contact_code", "Contact"),
            ("contact_email", "Email"),
            ("outlet_code", "Outlet"),
            ("production_code", "Production"),
            ("curtain", "Curtain"),
        ],
    )
    return Result(rows, f"Unanswered past the RSVP deadline: {len(rows)}\n{text}")


def _parse_stars(value: str | None) -> int | None:
    """Parse ``4.5`` stars into half-stars; only whole/half stars count."""
    if value is None:
        return None
    text = value.strip()
    try:
        stars = float(text)
    except ValueError:
        raise ValidationError("stars must look like 4 or 4.5", code="bad_stars") from None
    doubled = stars * 2
    if doubled != int(doubled) or not 0 <= doubled <= 10:
        raise ValidationError("stars must be 0-5 in half-star steps", code="bad_stars")
    return int(doubled)


def _review_add(ctx: Context, args: argparse.Namespace) -> Result:
    review = press.record_review(
        ctx.conn,
        ctx.require_actor(),
        args.invitation,
        published_at=args.published_at,
        verdict=args.verdict,
        rating_half=_parse_stars(args.stars),
        headline=args.headline,
        url=args.url,
    )
    return Result(review, _review_text(review))


def _review_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = press.list_reviews(
        ctx.conn,
        production_code=args.production,
        outlet_code=args.outlet,
        status=args.status,
        breached_only=args.breached_only,
    )
    shown = [{**row, "stars_text": _stars(row["stars"])} for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "Review"),
                ("production_code", "Production"),
                ("outlet_code", "Outlet"),
                ("contact_name", "Critic"),
                ("verdict", "Verdict"),
                ("stars_text", "Rating"),
                ("published_at", "Published"),
                ("status", "Status"),
            ],
        ),
    )


def _review_show(ctx: Context, args: argparse.Namespace) -> Result:
    review = press.get_review(ctx.conn, args.review)
    return Result(review, _review_text(review))


def _review_retract(ctx: Context, args: argparse.Namespace) -> Result:
    review = press.retract_review(
        ctx.conn, ctx.require_actor(), args.review, at=args.at, reason=args.reason
    )
    return Result(review, _review_text(review))


def _quote_add(ctx: Context, args: argparse.Namespace) -> Result:
    quote = press.propose_quote(
        ctx.conn, ctx.require_actor(), args.review, quote=args.quote, attribution=args.attribution
    )
    return Result(quote, _quote_text(quote))


def _quote_approve(ctx: Context, args: argparse.Namespace) -> Result:
    quote = press.approve_quote(ctx.conn, ctx.require_actor(), args.quote_id, at=args.at)
    return Result(quote, _quote_text(quote))


def _quote_reject(ctx: Context, args: argparse.Namespace) -> Result:
    quote = press.reject_quote(ctx.conn, ctx.require_actor(), args.quote_id)
    return Result(quote, _quote_text(quote))


def _quote_use(ctx: Context, args: argparse.Namespace) -> Result:
    quote = press.use_quote(ctx.conn, ctx.require_actor(), args.quote_id, used_in=args.used_in)
    return Result(quote, _quote_text(quote))


def _quote_retire(ctx: Context, args: argparse.Namespace) -> Result:
    quote = press.retire_quote(ctx.conn, ctx.require_actor(), args.quote_id)
    return Result(quote, _quote_text(quote))


def _quote_sheet(ctx: Context, args: argparse.Namespace) -> Result:
    rows = press.quote_sheet(ctx.conn, args.production)
    lines = [
        f"“{row['quote']}” — {row['attribution']} ({_stars(row['stars'])}, {row['status']})"
        for row in rows
    ]
    return Result(rows, "\n".join(lines) if lines else "(no approved quotes)")


def _production_report(ctx: Context, args: argparse.Namespace) -> Result:
    report = press.production_report(ctx.conn, args.production)
    lines = [
        f"Press for {report['production_code']} ({report['title']}):"
        f" {report['invitations']} invitations, {report['reviews']} reviews",
        f"Response rate: {report['response_rate_pct']}%"
        f"  attendance: {report['attendance_rate_pct']}%"
        f"  no-shows: {report['no_show_rate_pct']}%",
        f"Average rating: {_stars(report['average_stars'])}",
        "Verdicts: " + (", ".join(f"{k} {v}" for k, v in report["verdicts"].items()) or "-"),
        f"Embargo breaches: {report['embargo_breaches']}  live quotes: {report['live_quotes']}",
    ]
    return Result(report, "\n".join(lines))


def _outlet_report(ctx: Context, args: argparse.Namespace) -> Result:
    report = press.outlet_report(ctx.conn, args.outlet)
    lines = [
        f"{report['outlet_name']} ({report['outlet_code']}, {report['reach_tier']}):"
        f" {report['invitations']} invitations, {report['reviews']} reviews",
        f"Attendance: {report['attendance_rate_pct']}%  no-shows: {report['no_shows']}",
        f"Average rating: {_stars(report['average_stars'])}"
        f"  embargo breaches: {report['embargo_breaches']}",
    ]
    return Result(report, "\n".join(lines))


def _breaches(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = press.embargo_breaches(ctx.conn)
    shown = [{**row, "stars_text": _stars(row["stars"])} for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "Review"),
                ("outlet_code", "Outlet"),
                ("contact_name", "Critic"),
                ("production_code", "Production"),
                ("published_at", "Published"),
                ("embargo_until", "Embargo until"),
            ],
        ),
    )


def register(subparsers: Any) -> None:
    """Register the ``press`` command group."""
    group = add_group(subparsers, "press", "Press nights, reviews and pull quotes")

    outlet_add = add_command(group, "outlet-add", "Register a media outlet", _outlet_add)
    outlet_add.add_argument("code")
    outlet_add.add_argument("name")
    outlet_add.add_argument("kind", choices=press.OUTLET_KINDS)
    outlet_add.add_argument("--reach", choices=press.REACH_TIERS, default="regional")
    outlet_add.add_argument("--website", default="")

    outlet_list = add_command(group, "outlet-list", "List media outlets", _outlet_list)
    outlet_list.add_argument("--kind", choices=press.OUTLET_KINDS)
    outlet_list.add_argument("--status", choices=("active", "inactive"))

    for name, help_text, status in (
        ("outlet-activate", "Reactivate an outlet", "active"),
        ("outlet-deactivate", "Deactivate an outlet", "inactive"),
    ):
        command = add_command(group, name, help_text, _outlet_status(status))
        command.add_argument("code")

    contact_add = add_command(group, "contact-add", "Add a press contact", _contact_add)
    contact_add.add_argument("outlet")
    contact_add.add_argument("code")
    contact_add.add_argument("name")
    contact_add.add_argument("email")
    contact_add.add_argument("--role", choices=press.CONTACT_ROLES, default="critic")

    contact_list = add_command(group, "contact-list", "List press contacts", _contact_list)
    contact_list.add_argument("--outlet")
    contact_list.add_argument("--role", choices=press.CONTACT_ROLES)

    for name, help_text, status in (
        ("contact-activate", "Reactivate a contact", "active"),
        ("contact-deactivate", "Deactivate a contact", "inactive"),
    ):
        command = add_command(group, name, help_text, _contact_status(status))
        command.add_argument("code")

    allocation = add_command(
        group, "allocation-set", "Set a performance's press cap and embargo", _allocation_set
    )
    allocation.add_argument("performance", type=int)
    allocation.add_argument("seat_cap", type=int)
    allocation.add_argument("rsvp_deadline")
    allocation.add_argument("embargo_until")
    allocation.add_argument("--notes", default="")

    allocation_show = add_command(
        group, "allocation-show", "Show a press allocation", _allocation_show
    )
    allocation_show.add_argument("performance", type=int)

    invite = add_command(group, "invite", "Invite a press contact", _invite)
    invite.add_argument("performance", type=int)
    invite.add_argument("contact")
    invite.add_argument("invited_at")
    invite.add_argument("--seats", type=int, default=1)
    invite.add_argument("--ticket-ref", default="")
    invite.add_argument("--notes", default="")

    invitation_list = add_command(group, "invite-list", "List invitations", _invitation_list)
    invitation_list.add_argument("--performance", type=int)
    invitation_list.add_argument("--production")
    invitation_list.add_argument("--contact")
    invitation_list.add_argument("--status", choices=press.INVITATION_STATUSES)

    invitation_show = add_command(group, "invite-show", "Show one invitation", _invitation_show)
    invitation_show.add_argument("invitation", type=int)

    accept = add_command(group, "rsvp-accept", "Record an accepted RSVP", _rsvp(True))
    accept.add_argument("invitation", type=int)
    accept.add_argument("at")
    accept.add_argument("--allow-late", action="store_true")

    decline = add_command(group, "rsvp-decline", "Record a declined RSVP", _rsvp(False))
    decline.add_argument("invitation", type=int)
    decline.add_argument("at")

    for name, help_text, handler in (
        ("attend", "Mark a critic as attended", _attend),
        ("no-show", "Mark an accepted critic as a no-show", _no_show),
        ("invite-cancel", "Cancel a live invitation", _invite_cancel),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("invitation", type=int)
        command.add_argument("at")

    chase = add_command(group, "chase", "Unanswered invitations past deadline", _chase)
    chase.add_argument("now")

    review_add = add_command(group, "review-add", "Record a published review", _review_add)
    review_add.add_argument("invitation", type=int)
    review_add.add_argument("published_at")
    review_add.add_argument("verdict", choices=press.VERDICTS)
    review_add.add_argument("--stars", help="0-5 in half-star steps, e.g. 4.5")
    review_add.add_argument("--headline", default="")
    review_add.add_argument("--url", default="")

    review_list = add_command(group, "review-list", "List reviews", _review_list)
    review_list.add_argument("--production")
    review_list.add_argument("--outlet")
    review_list.add_argument("--status", choices=("published", "retracted"))
    review_list.add_argument("--breached-only", action="store_true")

    review_show = add_command(group, "review-show", "Show one review", _review_show)
    review_show.add_argument("review", type=int)

    retract = add_command(group, "review-retract", "Retract a review", _review_retract)
    retract.add_argument("review", type=int)
    retract.add_argument("at")
    retract.add_argument("--reason", required=True)

    quote_add = add_command(group, "quote-add", "Propose a pull quote", _quote_add)
    quote_add.add_argument("review", type=int)
    quote_add.add_argument("quote")
    quote_add.add_argument("--attribution", default="")

    quote_approve = add_command(group, "quote-approve", "Approve a pull quote", _quote_approve)
    quote_approve.add_argument("quote_id", type=int)
    quote_approve.add_argument("at")

    for name, help_text, handler in (
        ("quote-reject", "Reject a proposed quote", _quote_reject),
        ("quote-retire", "Retire an approved/in-use quote", _quote_retire),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("quote_id", type=int)

    quote_use = add_command(group, "quote-use", "Put an approved quote into use", _quote_use)
    quote_use.add_argument("quote_id", type=int)
    quote_use.add_argument("used_in")

    sheet = add_command(group, "quote-sheet", "Approved quotes for a production", _quote_sheet)
    sheet.add_argument("production")

    report = add_command(group, "report", "Press report for a production", _production_report)
    report.add_argument("production")

    outlet_report = add_command(
        group, "outlet-report", "Track record for an outlet", _outlet_report
    )
    outlet_report.add_argument("outlet")

    add_command(group, "breaches", "Reviews published inside the embargo", _breaches)
