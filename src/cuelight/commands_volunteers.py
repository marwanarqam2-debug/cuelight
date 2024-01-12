"""CLI commands for the volunteer programme."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import volunteers
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_bp, format_cents, parse_cents


def _volunteer_text(volunteer: dict[str, Any]) -> str:
    shown = dict(volunteer)
    shown["roles"] = ", ".join(volunteer["roles"]) or "-"
    shown["skills"] = ", ".join(volunteer["skills"]) or "-"
    shown["badges"] = ", ".join(volunteer["badges"]) or "-"
    shown["check"] = (
        f"{volunteer['check_kind']}/{volunteer['check_status']}"
        f" to {volunteer['check_expires_on'] or '-'}"
    )
    return key_values(
        shown,
        [
            ("code", "Volunteer"),
            ("full_name", "Name"),
            ("email", "Email"),
            ("phone", "Phone"),
            ("status", "Status"),
            ("status_on", "Status since"),
            ("roles", "Roles"),
            ("skills", "Skills"),
            ("emergency_name", "Emergency contact"),
            ("emergency_phone", "Emergency phone"),
            ("check", "Background check"),
            ("references_received", "References received"),
            ("max_hours_per_week", "Max hours/week"),
            ("min_rest_hours", "Min rest (hours)"),
            ("credited_hours", "Credited hours"),
            ("badges", "Badges"),
        ],
    )


def _volunteer_table(rows: list[dict[str, Any]]) -> str:
    shown = [{**row, "roles": ",".join(row["roles"]) or "-"} for row in rows]
    return table(
        shown,
        [
            ("code", "Volunteer"),
            ("full_name", "Name"),
            ("status", "Status"),
            ("roles", "Roles"),
            ("check_status", "Check"),
            ("check_expires_on", "Check expires"),
            ("credited_hours", "Hours"),
        ],
    )


def _opportunity_text(opportunity: dict[str, Any]) -> str:
    lines = [
        key_values(
            opportunity,
            [
                ("code", "Opportunity"),
                ("title", "Title"),
                ("kind", "Kind"),
                ("venue_code", "Venue"),
                ("production_code", "Production"),
                ("performance_id", "Performance"),
                ("starts_at", "Starts"),
                ("ends_at", "Ends"),
                ("signup_deadline_at", "Sign-up deadline"),
                ("status", "Status"),
                ("capacity", "Capacity"),
                ("signed_up", "Signed up"),
                ("waitlisted", "Waitlisted"),
                ("places_left", "Places left"),
            ],
        ),
        "",
        table(
            opportunity["roles"],
            [
                ("role", "Role"),
                ("capacity", "Capacity"),
                ("signed_up", "Signed up"),
                ("waitlisted", "Waitlisted"),
                ("places_left", "Left"),
                ("requires_check", "Check"),
                ("required_training_kind", "Training"),
                ("required_skill", "Skill"),
                ("min_age", "Min age"),
            ],
        ),
    ]
    return "\n".join(lines)


def _opportunity_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Opportunity"),
            ("title", "Title"),
            ("kind", "Kind"),
            ("starts_at", "Starts"),
            ("status", "Status"),
            ("capacity", "Capacity"),
            ("signed_up", "Signed up"),
            ("places_left", "Left"),
        ],
    )


def _signup_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("volunteer_code", "Volunteer"),
            ("opportunity_code", "Opportunity"),
            ("role", "Role"),
            ("starts_at", "Starts"),
            ("status", "Status"),
            ("attendance", "Attendance"),
            ("credited_minutes", "Minutes"),
            ("strikes", "Strikes"),
        ],
    )


def _claim_table(rows: list[dict[str, Any]]) -> str:
    shown = [{**row, "amount": format_cents(int(row["amount_cents"]))} for row in rows]
    return table(
        shown,
        [
            ("code", "Claim"),
            ("volunteer_code", "Volunteer"),
            ("opportunity_code", "Opportunity"),
            ("kind", "Kind"),
            ("amount", "Amount"),
            ("status", "Status"),
            ("submitted_on", "Submitted"),
            ("submitted_by", "By"),
        ],
    )


def _split(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(part.strip() for part in value.split(",") if part.strip())


def _apply(ctx: Context, args: argparse.Namespace) -> Result:
    volunteer = volunteers.apply_volunteer(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        full_name=args.full_name,
        email=args.email,
        applied_on=args.applied_on,
        phone=args.phone,
        date_of_birth=args.date_of_birth,
        emergency_name=args.emergency_name,
        emergency_phone=args.emergency_phone,
        emergency_relation=args.emergency_relation,
        roles=_split(args.roles),
        skills=_split(args.skills),
        max_hours_per_week=args.max_hours,
        min_rest_hours=args.min_rest,
        notes=args.notes,
    )
    return Result(volunteer, _volunteer_text(volunteer))


def _list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.list_volunteers(
        ctx.conn, status=args.status, role=args.role, skill=args.skill
    )
    return Result(rows, _volunteer_table(rows))


def _show(ctx: Context, args: argparse.Namespace) -> Result:
    volunteer = volunteers.get_volunteer(ctx.conn, args.code)
    return Result(volunteer, _volunteer_text(volunteer))


def _update(ctx: Context, args: argparse.Namespace) -> Result:
    volunteer = volunteers.update_volunteer(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        phone=args.phone,
        emergency_name=args.emergency_name,
        emergency_phone=args.emergency_phone,
        emergency_relation=args.emergency_relation,
        max_hours_per_week=args.max_hours,
        min_rest_hours=args.min_rest,
        notes=args.notes,
    )
    return Result(volunteer, _volunteer_text(volunteer))


def _membership(ctx: Context, args: argparse.Namespace) -> Result:
    actions = {
        "role-add": volunteers.add_role,
        "role-remove": volunteers.remove_role,
        "skill-add": volunteers.add_skill,
        "skill-remove": volunteers.remove_skill,
    }
    volunteer = actions[args.action](ctx.conn, ctx.require_actor(), args.code, args.value)
    return Result(volunteer, _volunteer_text(volunteer))


def _reference_add(ctx: Context, args: argparse.Namespace) -> Result:
    reference = volunteers.add_reference(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        name=args.name,
        requested_on=args.requested_on,
        contact=args.contact,
        relation=args.relation,
    )
    return Result(
        reference,
        f"Reference #{reference['id']} requested from {reference['name']}"
        f" for {reference['volunteer_code']}.",
    )


def _reference_decide(ctx: Context, args: argparse.Namespace) -> Result:
    reference = volunteers.decide_reference(
        ctx.conn,
        ctx.require_actor(),
        args.reference_id,
        outcome=args.outcome,
        on=args.on,
        notes=args.notes,
    )
    return Result(
        reference,
        f"Reference #{reference['id']} marked {reference['status']}.",
    )


def _reference_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.list_references(ctx.conn, args.code)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("name", "Referee"),
                ("relation", "Relation"),
                ("status", "Status"),
                ("requested_on", "Requested"),
                ("received_on", "Received"),
            ],
        ),
    )


def _check_record(ctx: Context, args: argparse.Namespace) -> Result:
    volunteer = volunteers.record_check(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kind=args.kind,
        status=args.status,
        on=args.on,
        reference=args.reference,
        expires_on=args.expires_on,
        note=args.note,
    )
    return Result(volunteer, _volunteer_text(volunteer))


def _onboard(ctx: Context, args: argparse.Namespace) -> Result:
    actor = ctx.require_actor()
    if args.action == "interview":
        volunteer = volunteers.interview_volunteer(
            ctx.conn, actor, args.code, on=args.on, interviewer=args.interviewer
        )
    elif args.action == "checked":
        volunteer = volunteers.mark_checked(ctx.conn, actor, args.code, on=args.on)
    elif args.action == "trained":
        volunteer = volunteers.mark_trained(ctx.conn, actor, args.code, on=args.on)
    elif args.action == "activate":
        volunteer = volunteers.activate_volunteer(ctx.conn, actor, args.code, on=args.on)
    elif args.action == "suspend":
        volunteer = volunteers.suspend_volunteer(
            ctx.conn, actor, args.code, on=args.on, note=args.note or ""
        )
    elif args.action == "reinstate":
        volunteer = volunteers.reinstate_volunteer(
            ctx.conn, actor, args.code, on=args.on, note=args.note or ""
        )
    elif args.action == "leave":
        volunteer = volunteers.leave_volunteer(
            ctx.conn, actor, args.code, on=args.on, note=args.note or ""
        )
    elif args.action == "rejoin":
        volunteer = volunteers.rejoin_volunteer(ctx.conn, actor, args.code, on=args.on)
    else:
        volunteer = volunteers.reject_volunteer(
            ctx.conn, actor, args.code, on=args.on, note=args.note or ""
        )
    return Result(
        volunteer,
        f"Volunteer {volunteer['code']} is now {volunteer['status']}.",
    )


def _course_create(ctx: Context, args: argparse.Namespace) -> Result:
    course = volunteers.create_course(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        title=args.title,
        kind=args.kind,
        provider=args.provider,
        validity_months=args.validity_months,
        duration_minutes=args.duration_minutes,
    )
    return Result(course, f"Course {course['code']} ({course['kind']}) created.")


def _course_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.list_courses(ctx.conn, kind=args.kind, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Course"),
                ("title", "Title"),
                ("kind", "Kind"),
                ("validity_months", "Valid (months)"),
                ("status", "Status"),
                ("passed", "Passed"),
            ],
        ),
    )


def _course_retire(ctx: Context, args: argparse.Namespace) -> Result:
    course = volunteers.retire_course(ctx.conn, ctx.require_actor(), args.code)
    return Result(course, f"Course {course['code']} retired.")


def _training_record(ctx: Context, args: argparse.Namespace) -> Result:
    completion = volunteers.record_training(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.course,
        completed_on=args.completed_on,
        outcome=args.outcome,
        assessor=args.assessor,
        score_percent=args.score,
    )
    return Result(
        completion,
        f"{completion['volunteer_code']} {completion['outcome']}"
        f" {completion['course_code']}; expires {completion['expires_on'] or 'never'}.",
    )


def _training_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.list_training(ctx.conn, args.code, kind=args.kind)
    return Result(
        rows,
        table(
            rows,
            [
                ("course_code", "Course"),
                ("course_kind", "Kind"),
                ("completed_on", "Completed"),
                ("expires_on", "Expires"),
                ("outcome", "Outcome"),
                ("assessor", "Assessor"),
            ],
        ),
    )


def _opportunity_create(ctx: Context, args: argparse.Namespace) -> Result:
    opportunity = volunteers.create_opportunity(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        title=args.title,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        kind=args.kind,
        venue_code=args.venue,
        performance_id=args.performance_id,
        signup_deadline_at=args.deadline,
        travel_cap_cents=parse_cents(args.travel_cap, "travel_cap"),
        meal_cap_cents=parse_cents(args.meal_cap, "meal_cap"),
        notes=args.notes,
    )
    return Result(opportunity, _opportunity_text(opportunity))


def _opportunity_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.list_opportunities(
        ctx.conn,
        status=args.status,
        venue_code=args.venue,
        performance_id=args.performance_id,
        kind=args.kind,
    )
    return Result(rows, _opportunity_table(rows))


def _opportunity_show(ctx: Context, args: argparse.Namespace) -> Result:
    opportunity = volunteers.get_opportunity(ctx.conn, args.code)
    return Result(opportunity, _opportunity_text(opportunity))


def _opportunity_role_add(ctx: Context, args: argparse.Namespace) -> Result:
    role = volunteers.add_opportunity_role(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        role=args.role,
        capacity=args.capacity,
        requires_check=not args.no_check,
        required_training_kind=args.training,
        required_skill=args.skill,
        min_age=args.min_age,
    )
    return Result(
        role,
        f"Role {role['role']} x{role['capacity']} added to" f" {role['opportunity_code']}.",
    )


def _opportunity_role_capacity(ctx: Context, args: argparse.Namespace) -> Result:
    role = volunteers.set_role_capacity(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.role,
        capacity=args.capacity,
        on=args.on,
    )
    return Result(
        role,
        f"Role {role['role']} on {role['opportunity_code']} now holds"
        f" {role['capacity']} ({role['signed_up']} signed up,"
        f" {role['waitlisted']} waitlisted).",
    )


def _opportunity_transition(ctx: Context, args: argparse.Namespace) -> Result:
    actor = ctx.require_actor()
    if args.action == "open":
        opportunity = volunteers.open_opportunity(ctx.conn, actor, args.code, on=args.on)
    elif args.action == "close":
        opportunity = volunteers.close_opportunity(
            ctx.conn, actor, args.code, on=args.on, note=args.note or ""
        )
    elif args.action == "cancel":
        opportunity = volunteers.cancel_opportunity(
            ctx.conn, actor, args.code, on=args.on, note=args.note or ""
        )
    else:
        opportunity = volunteers.complete_opportunity(ctx.conn, actor, args.code, on=args.on)
    return Result(
        opportunity,
        f"Opportunity {opportunity['code']} is now {opportunity['status']}.",
    )


def _eligibility(ctx: Context, args: argparse.Namespace) -> Result:
    answer = volunteers.check_eligibility(
        ctx.conn, args.code, args.opportunity, args.role, on=args.on
    )
    if answer["eligible"]:
        text = (
            f"{answer['volunteer_code']} is eligible for {answer['role']}"
            f" on {answer['opportunity_code']}"
            f" ({answer['places_left']} places left)."
        )
        return Result(answer, text)
    reasons = "; ".join(str(r["message"]) for r in answer["reasons"])
    text = f"{answer['volunteer_code']} is not eligible: {reasons}."
    return Result(answer, text, exit_code=1)


def _signup(ctx: Context, args: argparse.Namespace) -> Result:
    signup = volunteers.sign_up(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.opportunity,
        args.role,
        on=args.on,
        waitlist=args.waitlist,
    )
    return Result(
        signup,
        f"Sign-up #{signup['id']}: {signup['volunteer_code']}"
        f" {signup['status']} as {signup['role']}"
        f" on {signup['opportunity_code']}.",
    )


def _signup_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    signup = volunteers.cancel_signup(
        ctx.conn,
        ctx.require_actor(),
        args.signup_id,
        on=args.on,
        reason=args.reason,
        at=args.at,
    )
    return Result(
        signup,
        f"Sign-up #{signup['id']} cancelled ({signup['strikes']} strikes).",
    )


def _signup_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.list_signups(
        ctx.conn,
        volunteer_code=args.volunteer,
        opportunity_code=args.opportunity,
        status=args.status,
    )
    return Result(rows, _signup_table(rows))


def _attendance(ctx: Context, args: argparse.Namespace) -> Result:
    signup = volunteers.record_attendance(
        ctx.conn,
        ctx.require_actor(),
        args.signup_id,
        outcome=args.outcome,
        on=args.on,
        checked_in_at=args.checked_in,
        checked_out_at=args.checked_out,
        note=args.note,
    )
    text = (
        f"Sign-up #{signup['id']} marked {signup['attendance']}"
        f" ({signup['credited_minutes']} minutes credited,"
        f" {signup['strikes']} strikes)."
    )
    if signup["badges_awarded"]:
        text += f" Badges awarded: {', '.join(signup['badges_awarded'])}."
    if signup["auto_suspended"]:
        text += " Volunteer auto-suspended on reliability strikes."
    return Result(signup, text)


def _strike_void(ctx: Context, args: argparse.Namespace) -> Result:
    signup = volunteers.void_strike(ctx.conn, ctx.require_actor(), args.signup_id, note=args.note)
    return Result(signup, f"Strikes on sign-up #{signup['id']} voided.")


def _claim_submit(ctx: Context, args: argparse.Namespace) -> Result:
    claim = volunteers.submit_claim(
        ctx.conn,
        ctx.require_actor(),
        args.signup_id,
        code=args.code,
        kind=args.kind,
        amount_cents=parse_cents(args.amount, "amount"),
        submitted_on=args.submitted_on,
        description=args.description,
        receipt_reference=args.receipt,
    )
    return Result(claim, _claim_table([claim]))


def _claim_decide(ctx: Context, args: argparse.Namespace) -> Result:
    claim = volunteers.decide_claim(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        approve=args.action == "approve",
        on=args.on,
        note=args.note,
    )
    return Result(claim, f"Claim {claim['code']} {claim['status']}.")


def _claim_pay(ctx: Context, args: argparse.Namespace) -> Result:
    claim = volunteers.pay_claim(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        paid_on=args.paid_on,
        reference=args.reference,
    )
    return Result(
        claim,
        f"Claim {claim['code']} paid {format_cents(int(claim['amount_cents']))}.",
    )


def _claim_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.list_claims(ctx.conn, volunteer_code=args.volunteer, status=args.status)
    return Result(rows, _claim_table(rows))


def _coverage(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.coverage_report(
        ctx.conn, performance_id=args.performance_id, venue_code=args.venue
    )
    shown = [{**row, "coverage": format_bp(int(row["coverage_bp"]))} for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("opportunity_code", "Opportunity"),
                ("production_code", "Production"),
                ("starts_at", "Starts"),
                ("role", "Role"),
                ("capacity", "Capacity"),
                ("signed_up", "Signed up"),
                ("shortfall", "Shortfall"),
                ("coverage", "Coverage"),
                ("waitlisted", "Waitlisted"),
            ],
        ),
    )


def _expiry(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.expiry_report(ctx.conn, on=args.on, within_days=args.within_days)
    return Result(
        rows,
        table(
            rows,
            [
                ("volunteer_code", "Volunteer"),
                ("item", "Item"),
                ("expires_on", "Expires"),
                ("days_left", "Days left"),
                ("overdue", "Overdue"),
            ],
        ),
    )


def _hours(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.hours_report(ctx.conn, starts_on=args.starts_on, ends_on=args.ends_on)
    shown = [{**row, "expenses": format_cents(int(row["expenses_paid_cents"]))} for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("volunteer_code", "Volunteer"),
                ("status", "Status"),
                ("shifts", "Shifts"),
                ("credited_hours", "Hours"),
                ("credited_minutes", "Minutes"),
                ("expenses", "Expenses paid"),
            ],
        ),
    )


def _reliability(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.reliability_report(ctx.conn, on=args.on)
    shown = [
        {
            **row,
            "attendance": (
                format_bp(int(row["attendance_bp"])) if row["attendance_bp"] is not None else "-"
            ),
        }
        for row in rows
    ]
    return Result(
        rows,
        table(
            shown,
            [
                ("volunteer_code", "Volunteer"),
                ("status", "Status"),
                ("due_shifts", "Due"),
                ("attended", "Attended"),
                ("late", "Late"),
                ("no_shows", "No-shows"),
                ("excused", "Excused"),
                ("attendance", "Attendance"),
                ("live_strikes", "Strikes"),
            ],
        ),
    )


def _milestones(ctx: Context, args: argparse.Namespace) -> Result:
    rows = volunteers.list_milestones(ctx.conn, args.volunteer)
    return Result(
        rows,
        table(
            rows,
            [
                ("volunteer_code", "Volunteer"),
                ("badge", "Badge"),
                ("threshold_hours", "Hours"),
                ("awarded_on", "Awarded"),
            ],
        ),
    )


def register(subparsers: Any) -> None:
    """Register the ``volunteer`` command group."""
    group = add_group(subparsers, "volunteer", "Volunteer programme and shifts")

    apply_cmd = add_command(group, "apply", "Register a volunteer application", _apply)
    apply_cmd.add_argument("code")
    apply_cmd.add_argument("full_name")
    apply_cmd.add_argument("email")
    apply_cmd.add_argument("applied_on")
    apply_cmd.add_argument("--phone", default="")
    apply_cmd.add_argument("--date-of-birth")
    apply_cmd.add_argument("--emergency-name", default="")
    apply_cmd.add_argument("--emergency-phone", default="")
    apply_cmd.add_argument("--emergency-relation", default="")
    apply_cmd.add_argument("--roles", help="comma-separated roles")
    apply_cmd.add_argument("--skills", help="comma-separated skills")
    apply_cmd.add_argument("--max-hours", type=int, default=16)
    apply_cmd.add_argument("--min-rest", type=int, default=11)
    apply_cmd.add_argument("--notes", default="")

    listing = add_command(group, "list", "List volunteers", _list)
    listing.add_argument("--status", choices=volunteers.STATUSES)
    listing.add_argument("--role", choices=volunteers.ROLES)
    listing.add_argument("--skill", choices=volunteers.SKILLS)

    show = add_command(group, "show", "Show one volunteer", _show)
    show.add_argument("code")

    update = add_command(group, "update", "Update contact details and limits", _update)
    update.add_argument("code")
    update.add_argument("--phone")
    update.add_argument("--emergency-name")
    update.add_argument("--emergency-phone")
    update.add_argument("--emergency-relation")
    update.add_argument("--max-hours", type=int)
    update.add_argument("--min-rest", type=int)
    update.add_argument("--notes")

    for action, help_text in (
        ("role-add", "Give a volunteer a role"),
        ("role-remove", "Remove a volunteer's role"),
        ("skill-add", "Record a volunteer's skill"),
        ("skill-remove", "Remove a volunteer's skill"),
    ):
        command = add_command(group, action, help_text, _membership)
        command.add_argument("code")
        command.add_argument(
            "value",
            choices=volunteers.ROLES if action.startswith("role") else volunteers.SKILLS,
        )
        command.set_defaults(action=action)

    reference_add = add_command(group, "reference-add", "Request a reference", _reference_add)
    reference_add.add_argument("code")
    reference_add.add_argument("name")
    reference_add.add_argument("requested_on")
    reference_add.add_argument("--contact", default="")
    reference_add.add_argument("--relation", default="")

    reference_decide = add_command(
        group, "reference-decide", "Mark a reference received/declined", _reference_decide
    )
    reference_decide.add_argument("reference_id", type=int)
    reference_decide.add_argument("outcome", choices=("received", "declined"))
    reference_decide.add_argument("on")
    reference_decide.add_argument("--notes", default="")

    reference_list = add_command(group, "reference-list", "List references", _reference_list)
    reference_list.add_argument("code")

    check = add_command(group, "check-record", "Record a background check", _check_record)
    check.add_argument("code")
    check.add_argument("kind", choices=volunteers.CHECK_KINDS)
    check.add_argument("status", choices=volunteers.CHECK_STATUSES)
    check.add_argument("on")
    check.add_argument("--reference", default="")
    check.add_argument("--expires-on")
    check.add_argument("--note", default="")

    for action, help_text in (
        ("interview", "Record a passed interview"),
        ("checked", "Mark checked (check + references)"),
        ("trained", "Mark trained (core training current)"),
        ("activate", "Activate a trained volunteer"),
        ("suspend", "Suspend a volunteer"),
        ("reinstate", "Reinstate a suspended volunteer"),
        ("leave", "Mark a volunteer as left"),
        ("rejoin", "Rejoin after leaving"),
        ("reject", "Reject an applicant"),
    ):
        command = add_command(group, action, help_text, _onboard)
        command.add_argument("code")
        command.add_argument("on")
        if action == "interview":
            command.add_argument("--interviewer", required=True)
        else:
            command.set_defaults(interviewer="")
        if action in ("suspend", "reject"):
            command.add_argument("--note", required=True)
        elif action in ("reinstate", "leave"):
            command.add_argument("--note", default="")
        else:
            command.set_defaults(note=None)
        command.set_defaults(action=action)

    course_create = add_command(group, "course-create", "Create a training course", _course_create)
    course_create.add_argument("code")
    course_create.add_argument("title")
    course_create.add_argument("kind", choices=volunteers.TRAINING_KINDS)
    course_create.add_argument("--provider", default="")
    course_create.add_argument("--validity-months", type=int, default=12)
    course_create.add_argument("--duration-minutes", type=int, default=60)

    course_list = add_command(group, "course-list", "List training courses", _course_list)
    course_list.add_argument("--kind", choices=volunteers.TRAINING_KINDS)
    course_list.add_argument("--status", choices=volunteers.COURSE_STATUSES)

    course_retire = add_command(group, "course-retire", "Retire a course", _course_retire)
    course_retire.add_argument("code")

    training = add_command(group, "training-record", "Record a completion", _training_record)
    training.add_argument("code")
    training.add_argument("course")
    training.add_argument("completed_on")
    training.add_argument("--outcome", choices=volunteers.COMPLETION_OUTCOMES, default="passed")
    training.add_argument("--assessor", default="")
    training.add_argument("--score", type=int)

    training_list = add_command(group, "training-list", "List completions", _training_list)
    training_list.add_argument("code")
    training_list.add_argument("--kind", choices=volunteers.TRAINING_KINDS)

    opp_create = add_command(
        group, "opportunity-create", "Draft a shift opportunity", _opportunity_create
    )
    opp_create.add_argument("code")
    opp_create.add_argument("title")
    opp_create.add_argument("starts_at")
    opp_create.add_argument("ends_at")
    opp_create.add_argument("--kind", choices=volunteers.OPPORTUNITY_KINDS, default="performance")
    opp_create.add_argument("--venue")
    opp_create.add_argument("--performance-id", type=int)
    opp_create.add_argument("--deadline")
    opp_create.add_argument("--travel-cap", default="15.00")
    opp_create.add_argument("--meal-cap", default="10.00")
    opp_create.add_argument("--notes", default="")

    opp_list = add_command(group, "opportunity-list", "List opportunities", _opportunity_list)
    opp_list.add_argument("--status", choices=volunteers.OPPORTUNITY_STATUSES)
    opp_list.add_argument("--venue")
    opp_list.add_argument("--performance-id", type=int)
    opp_list.add_argument("--kind", choices=volunteers.OPPORTUNITY_KINDS)

    opp_show = add_command(group, "opportunity-show", "Show an opportunity", _opportunity_show)
    opp_show.add_argument("code")

    role_add = add_command(
        group, "opportunity-role-add", "Add a role to an opportunity", _opportunity_role_add
    )
    role_add.add_argument("code")
    role_add.add_argument("role", choices=volunteers.ROLES)
    role_add.add_argument("--capacity", type=int, default=1)
    role_add.add_argument("--no-check", action="store_true", help="no background check needed")
    role_add.add_argument("--training", choices=volunteers.TRAINING_KINDS)
    role_add.add_argument("--skill", choices=volunteers.SKILLS)
    role_add.add_argument("--min-age", type=int, default=16)

    role_capacity = add_command(
        group,
        "opportunity-role-capacity",
        "Resize an opportunity role",
        _opportunity_role_capacity,
    )
    role_capacity.add_argument("code")
    role_capacity.add_argument("role", choices=volunteers.ROLES)
    role_capacity.add_argument("capacity", type=int)
    role_capacity.add_argument("on")

    for action, help_text in (
        ("opportunity-open", "Open an opportunity for sign-ups"),
        ("opportunity-close", "Close sign-ups early"),
        ("opportunity-cancel", "Cancel an opportunity"),
        ("opportunity-complete", "Complete an opportunity"),
    ):
        command = add_command(group, action, help_text, _opportunity_transition)
        command.add_argument("code")
        command.add_argument("on")
        if action in ("opportunity-close", "opportunity-cancel"):
            command.add_argument("--note", required=True)
        else:
            command.set_defaults(note=None)
        command.set_defaults(action=action.removeprefix("opportunity-"))

    eligibility = add_command(group, "eligibility", "May a volunteer take a role?", _eligibility)
    eligibility.add_argument("code")
    eligibility.add_argument("opportunity")
    eligibility.add_argument("role", choices=volunteers.ROLES)
    eligibility.add_argument("on")

    signup = add_command(group, "signup", "Sign a volunteer up for a role", _signup)
    signup.add_argument("code")
    signup.add_argument("opportunity")
    signup.add_argument("role", choices=volunteers.ROLES)
    signup.add_argument("on")
    signup.add_argument("--waitlist", action="store_true", help="waitlist if the role is full")

    signup_cancel = add_command(group, "signup-cancel", "Cancel a sign-up", _signup_cancel)
    signup_cancel.add_argument("signup_id", type=int)
    signup_cancel.add_argument("on")
    signup_cancel.add_argument("--at", help="cancellation datetime, for the 24h strike rule")
    signup_cancel.add_argument("--reason", default="")

    signup_list = add_command(group, "signup-list", "List sign-ups", _signup_list)
    signup_list.add_argument("--volunteer")
    signup_list.add_argument("--opportunity")
    signup_list.add_argument("--status", choices=volunteers.SIGNUP_STATUSES)

    attendance = add_command(group, "attendance", "Record attendance", _attendance)
    attendance.add_argument("signup_id", type=int)
    attendance.add_argument("outcome", choices=volunteers.ATTENDANCE_OUTCOMES)
    attendance.add_argument("on")
    attendance.add_argument("--checked-in")
    attendance.add_argument("--checked-out")
    attendance.add_argument("--note", default="")

    strike_void = add_command(group, "strike-void", "Void strikes on appeal", _strike_void)
    strike_void.add_argument("signup_id", type=int)
    strike_void.add_argument("--note", required=True)

    claim_submit = add_command(group, "claim-submit", "Submit an expense claim", _claim_submit)
    claim_submit.add_argument("signup_id", type=int)
    claim_submit.add_argument("code")
    claim_submit.add_argument("kind", choices=volunteers.EXPENSE_KINDS)
    claim_submit.add_argument("amount")
    claim_submit.add_argument("submitted_on")
    claim_submit.add_argument("--description", default="")
    claim_submit.add_argument("--receipt", default="")

    for action in ("approve", "reject"):
        command = add_command(
            group, f"claim-{action}", f"{action.title()} an expense claim", _claim_decide
        )
        command.add_argument("code")
        command.add_argument("on")
        command.add_argument(
            "--note", default="" if action == "approve" else None, required=action == "reject"
        )
        command.set_defaults(action=action)

    claim_pay = add_command(group, "claim-pay", "Pay an approved claim", _claim_pay)
    claim_pay.add_argument("code")
    claim_pay.add_argument("paid_on")
    claim_pay.add_argument("--reference", default="")

    claim_list = add_command(group, "claim-list", "List expense claims", _claim_list)
    claim_list.add_argument("--volunteer")
    claim_list.add_argument("--status", choices=volunteers.EXPENSE_STATUSES)

    coverage = add_command(group, "coverage", "Roster coverage report", _coverage)
    coverage.add_argument("--performance-id", type=int)
    coverage.add_argument("--venue")

    expiry = add_command(group, "expiry", "Check/training expiry horizon", _expiry)
    expiry.add_argument("on")
    expiry.add_argument("--within-days", type=int, default=90)

    hours = add_command(group, "hours", "Hours summary per volunteer", _hours)
    hours.add_argument("starts_on")
    hours.add_argument("ends_on")

    reliability = add_command(group, "reliability", "Reliability report", _reliability)
    reliability.add_argument("on")

    milestones = add_command(group, "milestones", "Recognition badges", _milestones)
    milestones.add_argument("--volunteer")
