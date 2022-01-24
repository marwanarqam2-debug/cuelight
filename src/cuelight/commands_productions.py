"""CLI commands for seasons, productions, scripts and roles."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import productions
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table


def _production_text(p: dict[str, Any]) -> str:
    return key_values(
        p,
        [
            ("code", "Code"),
            ("title", "Title"),
            ("status", "Status"),
            ("season_code", "Season"),
            ("venue_code", "Venue"),
            ("stage_code", "Stage"),
            ("genre", "Genre"),
            ("runtime_minutes", "Runtime (min)"),
            ("intervals", "Intervals"),
            ("age_guidance", "Age guidance"),
            ("opens_on", "Opens"),
            ("closes_on", "Closes"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register ``season``, ``production``, ``script`` and ``role`` groups."""
    season = add_group(subparsers, "season", "Manage seasons")
    add = add_command(season, "add", "Add a season", _season_add)
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("starts_on")
    add.add_argument("ends_on")
    add_command(season, "list", "List seasons", _season_list)
    status = add_command(season, "status", "Advance a season", _season_status)
    status.add_argument("code")
    status.add_argument("status", choices=productions.SEASON_STATUSES)

    production = add_group(subparsers, "production", "Manage productions")
    add = add_command(production, "add", "Propose a production", _production_add)
    add.add_argument("code")
    add.add_argument("title")
    add.add_argument("--season")
    add.add_argument("--genre", default="")
    add.add_argument("--synopsis", default="")
    add.add_argument("--runtime-minutes", type=int, default=0)
    add.add_argument("--intervals", type=int, default=0)
    add.add_argument("--age-guidance", default="")
    add.add_argument("--opens-on")
    add.add_argument("--closes-on")
    listing = add_command(production, "list", "List productions", _production_list)
    listing.add_argument("--season")
    listing.add_argument("--status", choices=productions.PRODUCTION_STATUSES)
    show = add_command(production, "show", "Show one production", _production_show)
    show.add_argument("code")
    assign = add_command(production, "assign-stage", "Place on a stage", _assign_stage)
    assign.add_argument("code")
    assign.add_argument("venue")
    assign.add_argument("stage")
    status = add_command(production, "status", "Move through the lifecycle", _production_status)
    status.add_argument("code")
    status.add_argument("status", choices=productions.PRODUCTION_STATUSES)

    script = add_group(subparsers, "script", "Acts and scenes")
    act = add_command(script, "add-act", "Add an act", _act_add)
    act.add_argument("production")
    act.add_argument("act_number", type=int)
    act.add_argument("--title", default="")
    scene = add_command(script, "add-scene", "Add a scene", _scene_add)
    scene.add_argument("production")
    scene.add_argument("act_number", type=int)
    scene.add_argument("scene_number", type=int)
    scene.add_argument("--title", default="")
    scene.add_argument("--location", default="")
    scene.add_argument("--synopsis", default="")
    scene.add_argument("--pages", type=int, default=0)
    scene.add_argument("--est-minutes", type=int, default=0)
    show = add_command(script, "show", "Script breakdown with roll-ups", _script_show)
    show.add_argument("production")

    role = add_group(subparsers, "role", "Characters/roles in a production")
    add = add_command(role, "add", "Add a role", _role_add)
    add.add_argument("production")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--description", default="")
    add.add_argument("--age-min", type=int)
    add.add_argument("--age-max", type=int)
    add.add_argument("--singing", action="store_true")
    add.add_argument("--dancing", action="store_true")
    add.add_argument("--ensemble", action="store_true")
    add.add_argument("--understudy-required", action="store_true")
    listing = add_command(role, "list", "List roles", _role_list)
    listing.add_argument("production")
    listing.add_argument("--include-cut", action="store_true")
    cut = add_command(role, "cut", "Cut a role", _role_cut)
    cut.add_argument("production")
    cut.add_argument("code")


def _season_add(ctx: Context, args: argparse.Namespace) -> Result:
    season = productions.add_season(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
    )
    text = key_values(
        season,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("status", "Status"),
        ],
    )
    return Result(season, text)


def _season_list(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = productions.list_seasons(ctx.conn)
    text = table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("status", "Status"),
            ("productions", "Productions"),
        ],
    )
    return Result(rows, text)


def _season_status(ctx: Context, args: argparse.Namespace) -> Result:
    season = productions.set_season_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(season, f"Season {season['code']} is now {season['status']}.")


def _production_add(ctx: Context, args: argparse.Namespace) -> Result:
    production = productions.add_production(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        title=args.title,
        season_code=args.season,
        genre=args.genre,
        synopsis=args.synopsis,
        runtime_minutes=args.runtime_minutes,
        intervals=args.intervals,
        age_guidance=args.age_guidance,
        opens_on=args.opens_on,
        closes_on=args.closes_on,
    )
    return Result(production, _production_text(production))


def _production_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = productions.list_productions(ctx.conn, season_code=args.season, status=args.status)
    text = table(
        rows,
        [
            ("code", "Code"),
            ("title", "Title"),
            ("status", "Status"),
            ("season_code", "Season"),
            ("stage_code", "Stage"),
            ("opens_on", "Opens"),
            ("roles", "Roles"),
        ],
    )
    return Result(rows, text)


def _production_show(ctx: Context, args: argparse.Namespace) -> Result:
    production = productions.get_production(ctx.conn, args.code)
    return Result(production, _production_text(production))


def _assign_stage(ctx: Context, args: argparse.Namespace) -> Result:
    production = productions.assign_stage(
        ctx.conn, ctx.require_actor(), args.code, args.venue, args.stage
    )
    return Result(production, _production_text(production))


def _production_status(ctx: Context, args: argparse.Namespace) -> Result:
    production = productions.set_production_status(
        ctx.conn, ctx.require_actor(), args.code, args.status
    )
    return Result(
        production,
        f"Production {production['code']} is now {production['status']}.",
    )


def _act_add(ctx: Context, args: argparse.Namespace) -> Result:
    act = productions.add_act(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.act_number,
        title=args.title,
    )
    return Result(act, f"Act {act['act_number']} added to {act['production_code']}.")


def _scene_add(ctx: Context, args: argparse.Namespace) -> Result:
    scene = productions.add_scene(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.act_number,
        args.scene_number,
        title=args.title,
        location=args.location,
        synopsis=args.synopsis,
        pages=args.pages,
        est_minutes=args.est_minutes,
    )
    return Result(
        scene,
        f"Scene {scene['act_number']}.{scene['scene_number']} added "
        f"to {scene['production_code']}.",
    )


def _script_show(ctx: Context, args: argparse.Namespace) -> Result:
    breakdown = productions.script_breakdown(ctx.conn, args.production)
    lines = [f"{breakdown['production_code']}: {breakdown['title']}"]
    for act in breakdown["acts"]:
        heading = f"Act {act['act_number']}"
        if act["title"]:
            heading += f" - {act['title']}"
        heading += f" ({act['pages']} pages, ~{act['est_minutes']} min)"
        lines.append(heading)
        for scene in act["scenes"]:
            line = f"  {act['act_number']}.{scene['scene_number']}"
            if scene["title"]:
                line += f" {scene['title']}"
            if scene["location"]:
                line += f" [{scene['location']}]"
            line += f" ({scene['pages']}p, ~{scene['est_minutes']}m)"
            lines.append(line)
    lines.append(
        f"Total: {breakdown['total_pages']} pages, "
        f"script ~{breakdown['script_minutes']} min, "
        f"advertised {breakdown['advertised_runtime_minutes']} min, "
        f"{breakdown['intervals']} interval(s)."
    )
    return Result(breakdown, "\n".join(lines))


def _role_add(ctx: Context, args: argparse.Namespace) -> Result:
    role = productions.add_role(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        code=args.code,
        name=args.name,
        description=args.description,
        age_min=args.age_min,
        age_max=args.age_max,
        requires_singing=args.singing,
        requires_dancing=args.dancing,
        is_ensemble=args.ensemble,
        understudy_required=args.understudy_required,
    )
    return Result(role, f"Role {role['code']} ({role['name']}) added.")


def _role_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = productions.list_roles(ctx.conn, args.production, include_cut=args.include_cut)
    for row in rows:
        row["needs"] = ",".join(
            name
            for name, key in (
                ("singing", "requires_singing"),
                ("dancing", "requires_dancing"),
                ("ensemble", "is_ensemble"),
                ("understudy", "understudy_required"),
            )
            if row[key]
        )
    text = table(
        rows, [("code", "Code"), ("name", "Name"), ("status", "Status"), ("needs", "Needs")]
    )
    return Result(rows, text)


def _role_cut(ctx: Context, args: argparse.Namespace) -> Result:
    role = productions.cut_role(ctx.conn, ctx.require_actor(), args.production, args.code)
    return Result(role, f"Role {role['code']} cut.")
