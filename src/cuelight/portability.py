"""Data portability and the house digest.

**Export** writes every domain table to one JSON document, in foreign
key order, with row ids preserved. The audit trail, schema metadata,
transfer log and the settings table are deliberately excluded: an
export is the house's data, not its history or its local policy
(the operator registry travels; whether registered operators are
required does not). **Import** validates the whole document before
touching the database (format marker, known tables and columns, scalar
values, unique ids), then inserts in the same FK order inside one
transaction. Rows whose id already exists are either skipped or refuse
the whole import, per the conflict policy; ``dry_run`` performs the
real inserts and rolls them back, so its counts are exact. Every real
export, import and backup is recorded in ``data_transfer_runs`` and the
audit trail.

**Backup** uses SQLite's online backup into a fresh ``0600`` file,
refuses to overwrite, and verifies the copy with ``integrity_check``
before reporting success.

**Digest** is the morning report: performances coming up, front of
house cover that is short, invoices already overdue, and rights
licences and contracts expiring inside a window.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from cuelight import audit, foh, records
from cuelight.db import SCHEMA_VERSION, mutate, rows_list
from cuelight.errors import ConflictError, ValidationError
from cuelight.validation import bounded_int, parse_date

FORMAT = "cuelight-export"
FORMAT_VERSION = 1
CONFLICT_POLICIES = ("skip", "fail")

# Every domain table, parents before children, so an import can insert
# in this order with foreign keys on. The tables in EXCLUDED_TABLES are
# left out by design; together the two tuples name every table in the
# schema exactly once (asserted in tests/test_portability.py).
EXPORT_TABLES: tuple[str, ...] = (
    "venues",
    "stages",
    "seating_sections",
    "seats",
    "seasons",
    "productions",
    "acts",
    "scenes",
    "roles",
    "people",
    "contracts",
    "casting",
    "unavailability",
    "rehearsal_rooms",
    "rehearsals",
    "rehearsal_calls",
    "performances",
    "ticket_classes",
    "orders",
    "tickets",
    "stock_items",
    "stock_assignments",
    "fittings",
    "care_events",
    "stock_checkouts",
    "cue_lists",
    "cues",
    "cue_executions",
    "licensors",
    "licences",
    "royalty_statements",
    "royalty_statement_lines",
    "royalty_payments",
    "subscription_plans",
    "subscribers",
    "credit_redemptions",
    "subscription_renewals",
    "show_reports",
    "show_incidents",
    "performance_calls",
    "foh_shifts",
    "foh_assignments",
    "budgets",
    "budget_lines",
    "invoices",
    "invoice_lines",
    "invoice_payments",
    "tour_legs",
    "freight_shipments",
    "freight_items",
    "tour_roster",
    "risk_assessments",
    "hazards",
    "corrective_actions",
    "safety_inspections",
    "access_provisions",
    "access_requests",
    "access_equipment_pools",
    "access_equipment_allocations",
    "education_programmes",
    "education_sessions",
    "education_enrolments",
    "education_payments",
    "hire_clients",
    "hire_spaces",
    "hire_bookings",
    "hire_extras",
    "hire_payments",
    "donors",
    "giving_campaigns",
    "donations",
    "pledges",
    "pledge_payments",
    "sponsorships",
    "sponsorship_payments",
    "marketing_campaigns",
    "marketing_spend",
    "promo_codes",
    "promo_redemptions",
    "press_reviews",
    "audition_sessions",
    "audition_slots",
    "audition_applications",
    "audition_bookings",
    "audition_scores",
    "pay_rates",
    "pay_runs",
    "timesheet_entries",
    "pay_run_lines",
    "concession_products",
    "concession_batches",
    "concession_sales",
    "concession_sale_lines",
    "concession_allocations",
    "concession_wastage",
    "voucher_designs",
    "vouchers",
    "voucher_redemptions",
    "voucher_topups",
    "orchestra_chairs",
    "orchestra_assignments",
    "orchestra_rosters",
    "orchestra_roster_lines",
    "music_parts",
    "music_part_issues",
    "maintenance_assets",
    "maintenance_contracts",
    "work_orders",
    "service_records",
    "young_performers",
    "performance_licences",
    "chaperones",
    "young_calls",
    "coproductions",
    "coproduction_partners",
    "coproduction_settlements",
    "coproduction_entries",
    "settlement_lines",
    "settlement_payments",
    "captures",
    "capture_consents",
    "capture_releases",
    "streaming_sales",
    "pricing_policies",
    "pricing_rules",
    "price_adjustments",
    "cover_terms",
    "cover_absences",
    "cover_assignments",
    "waitlist_policies",
    "waitlist_entries",
    "waitlist_offers",
    "ticket_returns",
    "waitlist_offer_returns",
    "choreo_coordinators",
    "choreo_sequences",
    "choreo_participants",
    "choreo_consents",
    "choreo_checks",
    "choreo_incidents",
    "music_hire_agreements",
    "music_hire_parts",
    "music_hire_charges",
    "music_hire_payments",
    "note_sessions",
    "production_notes",
    "rig_positions",
    "fixtures",
    "dimmer_circuits",
    "rig_items",
    "rig_focus_checks",
    "trips",
    "travel_legs",
    "leg_passengers",
    "lodging_blocks",
    "lodging_rooms",
    "room_assignments",
    "per_diem_payments",
    "group_contracts",
    "group_contract_performances",
    "group_payments",
    "access_providers",
    "access_provider_kinds",
    "access_provider_bookings",
    "access_provider_payments",
    "access_coverage_targets",
    "patron_cases",
    "patron_case_events",
    "media_outlets",
    "press_contacts",
    "press_allocations",
    "press_invitations",
    "critic_reviews",
    "pull_quotes",
    "dressing_rooms",
    "dressing_allocations",
    "dressing_occupants",
    "dressing_turnovers",
    "dressing_keys",
    "scenic_workshops",
    "scenic_elements",
    "scenic_tasks",
    "scenic_costs",
    "scenic_signoffs",
    "scenic_moves",
    "diary_holds",
    "fx_certificates",
    "fx_stores",
    "fx_effects",
    "fx_batches",
    "fx_firings",
    "fx_incidents",
    "sound_packs",
    "sound_channels",
    "sound_checks",
    "sound_handoffs",
    "sound_faults",
    "projection_surfaces",
    "projection_servers",
    "projection_assets",
    "projection_outputs",
    "projection_cues",
    "projection_calibrations",
    "projection_faults",
    "projection_show_log",
    "health_practitioners",
    "health_episodes",
    "health_appointments",
    "health_payments",
    "automation_axes",
    "automation_inspections",
    "automation_certifications",
    "automation_moves",
    "automation_executions",
    "sustainability_factors",
    "sustainability_meters",
    "sustainability_meter_readings",
    "sustainability_activities",
    "sustainability_budgets",
    "sustainability_initiatives",
    "sustainability_offsets",
    "sustainability_offset_retirements",
    "archive_locations",
    "archive_items",
    "archive_appraisals",
    "archive_condition_checks",
    "archive_conservation",
    "archive_loans",
    "archive_digitisation",
    "archive_access_requests",
    "archive_deaccessions",
    "licensing_licences",
    "licensing_conditions",
    "licensing_renewals",
    "licensing_variations",
    "licensing_inspections",
    "licensing_inspection_actions",
    "licensing_notices",
    "licensing_fee_payments",
    "insurance_policies",
    "insurance_endorsements",
    "insurance_instalments",
    "insurance_premium_payments",
    "insurance_claims",
    "insurance_claim_reserves",
    "insurance_claim_payments",
    "volunteers",
    "volunteer_roles",
    "volunteer_skills",
    "volunteer_references",
    "volunteer_training_courses",
    "volunteer_training_completions",
    "volunteer_opportunities",
    "volunteer_opportunity_roles",
    "volunteer_signups",
    "volunteer_expense_claims",
    "volunteer_milestones",
    "grant_funders",
    "grant_programmes",
    "grant_applications",
    "grant_awards",
    "grant_conditions",
    "grant_milestones",
    "grant_tranches",
    "grant_spend",
    "grant_match_contributions",
    "grant_reports",
    "grant_variations",
    "grant_clawbacks",
    "grant_clawback_payments",
    "sponsor_licences",
    "immigration_applications",
    "certificates_of_sponsorship",
    "immigration_dependants",
    "immigration_fees",
    "right_to_work_checks",
    "immigration_events",
    "data_processors",
    "processing_activities",
    "privacy_dpias",
    "privacy_consents",
    "suppression_entries",
    "subject_requests",
    "legal_holds",
    "disposal_reviews",
    "data_breaches",
    "armoury_stores",
    "store_inspections",
    "armourers",
    "stage_weapons",
    "blank_lots",
    "weapon_custody",
    "weapon_incidents",
    "weapon_maintenance",
    "animal_handlers",
    "animal_housing",
    "animal_housing_inspections",
    "stage_animals",
    "animal_vet_checks",
    "animal_placements",
    "animal_engagements",
    "animal_appearances",
    "animal_signoffs",
    "animal_incidents",
    "animal_transports",
    "weather_sources",
    "weather_source_checks",
    "weather_forecasts",
    "weather_observations",
    "weather_limits",
    "weather_assessments",
    "weather_decisions",
    "weather_holds",
    "weather_comm_tasks",
    "weather_reschedule_proposals",
    "surtitle_scripts",
    "surtitle_revisions",
    "surtitle_cues",
    "surtitle_translations",
    "surtitle_boards",
    "surtitle_assignments",
    "surtitle_runs",
    "surtitle_incidents",
    "cloakroom_points",
    "cloakroom_deposits",
    "lost_property_items",
    "lost_property_claims",
    "wig_pieces",
    "wig_assignments",
    "makeup_designs",
    "makeup_stock",
    "makeup_patch_tests",
    "makeup_movements",
    "wig_care_jobs",
    "merch_products",
    "merch_stalls",
    "merch_stock",
    "merch_sales",
    "merch_sale_lines",
    "merch_refunds",
    "merch_movements",
    "merch_counts",
    "merch_count_lines",
    "merch_royalty_settlements",
    "literary_writers",
    "literary_submissions",
    "literary_reader_reports",
    "literary_commissions",
    "literary_milestones",
    "literary_drafts",
    "literary_draft_notes",
    "literary_readings",
    "literary_options",
    "literary_option_renewals",
    "hospitality_spaces",
    "hospitality_packages",
    "hospitality_bookings",
    "hospitality_payments",
    "hospitality_addons",
    "hospitality_requirements",
    "hospitality_invoices",
    "sponsors",
    "sponsorship_packages",
    "sponsorship_package_benefits",
    "sponsorship_agreements",
    "sponsorship_benefits",
    "sponsorship_instalments",
    "sponsorship_agreement_payments",
    "festivals",
    "festival_companies",
    "festival_submissions",
    "festival_slots",
    "festival_settlements",
    "festival_settlement_lines",
    "festival_payments",
    "commissioners",
    "commissioning_artists",
    "commissions",
    "commission_milestones",
    "commission_payments",
    "commission_readings",
    "residency_programmes",
    "residency_spaces",
    "residencies",
    "residency_spend",
    "residency_events",
    "gov_trustees",
    "gov_committees",
    "gov_committee_members",
    "gov_meetings",
    "gov_attendance",
    "gov_agenda_items",
    "gov_interests",
    "gov_filings",
    "gov_risks",
    "parking_lots",
    "parking_capacities",
    "parking_permits",
    "parking_sessions",
    "parking_notices",
    "ev_charging",
    "till_sessions",
    "till_movements",
    "till_counts",
    "banking_batches",
    "banking_batch_sessions",
    "card_settlements",
    "card_chargebacks",
    "security_staff",
    "door_shifts",
    "door_shift_requirements",
    "door_shift_assignments",
    "patron_incidents",
    "patron_bans",
    "ban_appeals",
    "incident_followups",
    "pyrotechnicians",
    "pyro_effect_types",
    "pyro_magazines",
    "pyro_magazine_capacities",
    "pyro_stock_lots",
    "pyro_firing_plans",
    "pyro_firing_cues",
    "pyro_stock_events",
    "artist_agencies",
    "artist_agents",
    "representation_agreements",
    "agent_engagements",
    "commission_statements",
    "commission_statement_lines",
    "agent_commission_payments",
    "taxrelief_productions",
    "taxrelief_categories",
    "taxrelief_expenditure",
    "taxrelief_claims",
    "taxrelief_claim_lines",
    "settlement_agreements",
    "settlement_statements",
    "settlement_contra_lines",
    "child_performers",
    "child_licences",
    "child_chaperones",
    "child_assignments",
    "rf_licences",
    "rf_channels",
    "rf_devices",
    "rf_assignments",
    "rf_incidents",
    "contractor_companies",
    "contractor_documents",
    "contractor_workers",
    "contractor_permits",
    "contractor_permit_workers",
    "working_rules",
    "call_terms",
    "call_sheets",
    "production_calls",
    "call_acknowledgements",
    "makeup_ops_designs",
    "makeup_ops_products",
    "makeup_ops_batches",
    "makeup_ops_patch_tests",
    "makeup_ops_sessions",
    "makeup_ops_applications",
    "makeup_ops_tools",
    "makeup_ops_tool_checkouts",
    "makeup_ops_cleaning_log",
    "makeup_ops_quick_changes",
    "makeup_ops_quick_change_steps",
    "intimacy_scenes",
    "intimacy_participants",
    "intimacy_boundaries",
    "intimacy_steps",
    "intimacy_rehearsals",
    "intimacy_rehearsal_attendees",
    "intimacy_riders",
    "intimacy_garments",
    "intimacy_garment_loans",
    "intimacy_checkins",
    "intimacy_incidents",
    "puppets",
    "puppet_operators",
    "puppet_controls",
    "puppet_assignments",
    "puppet_maintenance",
    "puppet_rehearsals",
    "puppet_rehearsal_attendees",
    "puppet_damage",
    "puppet_transport",
    "laser_units",
    "laser_operators",
    "laser_shows",
    "laser_cues",
    "laser_zones",
    "laser_measurements",
    "laser_checks",
    "laser_incidents",
    "laser_maintenance",
    "laser_hires",
    "drone_units",
    "drone_pilots",
    "drone_shows",
    "drone_zones",
    "drone_batteries",
    "drone_sorties",
    "drone_weather",
    "drone_checks",
    "drone_incidents",
    "drone_maintenance",
    "drone_hires",
    "power_generators",
    "power_boards",
    "power_cables",
    "power_circuits",
    "power_plans",
    "power_loads",
    "power_inspections",
    "power_tests",
    "power_fuel",
    "power_checks",
    "power_incidents",
    "power_maintenance",
    "power_hires",
    "water_tanks",
    "water_pumps",
    "water_operators",
    "water_plans",
    "water_rigs",
    "water_cues",
    "water_quality_tests",
    "water_dosing",
    "water_checks",
    "water_usage",
    "water_incidents",
    "water_maintenance",
    "water_hires",
    "flying_systems",
    "flying_hardware",
    "flying_operators",
    "flying_plots",
    "flying_performers",
    "flying_cues",
    "flying_cue_hardware",
    "flying_signoffs",
    "flying_checks",
    "flying_flights",
    "flying_incidents",
    "flying_maintenance",
    "flying_hires",
    "operators",
)

# Deliberately not exported: the audit trail and transfer log are the
# house's history, schema_meta is migration bookkeeping, and settings
# is local policy (see the module docstring).
EXCLUDED_TABLES: tuple[str, ...] = (
    "audit_log",
    "data_transfer_runs",
    "schema_meta",
    "settings",
)


class _DryRunRollback(Exception):
    """Internal control flow: roll the import transaction back."""


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    records.require_identifier(table, frozenset(EXPORT_TABLES), "table")
    return [str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]


def _primary_key(conn: sqlite3.Connection, table: str) -> list[str]:
    """Primary-key columns in key order (``id`` for most tables)."""
    records.require_identifier(table, frozenset(EXPORT_TABLES), "table")
    keyed = [
        (int(row["pk"]), str(row["name"]))
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        if int(row["pk"]) > 0
    ]
    return [name for _order, name in sorted(keyed)]


def _row_key(row: dict[str, Any], key_columns: list[str]) -> tuple[Any, ...]:
    return tuple(row.get(column) for column in key_columns)


def _record_run(
    conn: sqlite3.Connection,
    actor: str,
    kind: str,
    *,
    counts: dict[str, int],
    conflict_policy: str | None = None,
    detail: dict[str, Any] | None = None,
) -> int:
    """Insert a transfer-run row plus its audit row; call inside mutate."""
    cursor = conn.execute(
        "INSERT INTO data_transfer_runs (kind, actor, format_version, schema_version,"
        " conflict_policy, dry_run, table_counts, detail) VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
        (
            kind,
            actor,
            FORMAT_VERSION,
            SCHEMA_VERSION,
            conflict_policy,
            json.dumps(counts, sort_keys=True),
            json.dumps(detail or {}, sort_keys=True),
        ),
    )
    run_id = int(cursor.lastrowid or 0)
    audit.record(conn, actor, f"data.{kind}", "data_transfer_run", run_id, detail or {})
    return run_id


def list_runs(conn: sqlite3.Connection, *, limit: int = 20) -> list[dict[str, Any]]:
    """Recent export/import/backup runs, newest first."""
    bounded_int(limit, "limit", minimum=1, maximum=500)
    rows = rows_list(
        conn.execute(
            "SELECT * FROM data_transfer_runs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    )
    for row in rows:
        row["table_counts"] = json.loads(str(row["table_counts"]))
        row["detail"] = json.loads(str(row["detail"]))
    return rows


# ------------------------------------------------------------------- export


def build_export(conn: sqlite3.Connection) -> dict[str, Any]:
    """Build the export document for the current database."""
    tables: dict[str, list[dict[str, Any]]] = {}
    for table in EXPORT_TABLES:
        records.require_identifier(table, frozenset(EXPORT_TABLES), "table")
        order_columns = _primary_key(conn, table)
        for column in order_columns:
            records.require_identifier(column, frozenset(_columns(conn, table)), "column")
        order = ", ".join(order_columns) or "rowid"
        tables[table] = rows_list(
            conn.execute(f"SELECT * FROM {table} ORDER BY {order}").fetchall()
        )
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "counts": {table: len(rows) for table, rows in tables.items()},
        "tables": tables,
    }


def export_to_file(
    conn: sqlite3.Connection, actor: str, path: Path, *, force: bool = False
) -> dict[str, Any]:
    """Write the export JSON to ``path`` (0600, no overwrite unless forced)."""
    if path.exists() and not force:
        raise ConflictError(f"{path} already exists; pass --force to replace", code="file_exists")
    document = build_export(conn)
    text = json.dumps(document, indent=2, sort_keys=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    counts = {str(k): int(v) for k, v in document["counts"].items() if int(v)}
    with mutate(conn):
        run_id = _record_run(conn, actor, "export", counts=counts, detail={"path": str(path)})
    return {
        "path": str(path),
        "run_id": run_id,
        "schema_version": SCHEMA_VERSION,
        "counts": document["counts"],
        "total_rows": sum(int(v) for v in document["counts"].values()),
        "bytes": len(text.encode("utf-8")),
    }


# ------------------------------------------------------------------- import


def _validate_document(conn: sqlite3.Connection, document: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(document, dict):
        raise ValidationError("export document must be a JSON object", code="bad_export")
    if document.get("format") != FORMAT:
        raise ValidationError(f"document format must be {FORMAT!r}", code="bad_export")
    if document.get("format_version") != FORMAT_VERSION:
        raise ValidationError(
            f"unsupported format_version {document.get('format_version')!r}", code="bad_export"
        )
    tables = document.get("tables")
    if not isinstance(tables, dict):
        raise ValidationError("export document needs a 'tables' object", code="bad_export")
    unknown = sorted(set(tables) - set(EXPORT_TABLES))
    if unknown:
        raise ValidationError(f"unknown tables in export: {', '.join(unknown)}", code="bad_export")
    cleaned: dict[str, list[dict[str, Any]]] = {}
    for table in EXPORT_TABLES:
        rows = tables.get(table, [])
        if not isinstance(rows, list):
            raise ValidationError(f"tables.{table} must be a list", code="bad_export")
        allowed = set(_columns(conn, table))
        key_columns = _primary_key(conn, table)
        seen_keys: set[tuple[Any, ...]] = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValidationError(f"tables.{table} rows must be objects", code="bad_export")
            extra = sorted(set(row) - allowed)
            if extra:
                raise ValidationError(
                    f"tables.{table} has unknown columns: {', '.join(extra)}", code="bad_export"
                )
            for column in key_columns:
                value = row.get(column)
                if not isinstance(value, int) or isinstance(value, bool):
                    raise ValidationError(
                        f"tables.{table} rows need an integer {column}", code="bad_export"
                    )
            key = _row_key(row, key_columns)
            if key in seen_keys:
                raise ValidationError(f"tables.{table} repeats key {key}", code="bad_export")
            seen_keys.add(key)
            for column, value in row.items():
                if value is not None and not isinstance(value, int | str):
                    raise ValidationError(
                        f"tables.{table}.{column} must be a string, integer or null",
                        code="bad_export",
                    )
                if isinstance(value, bool):
                    raise ValidationError(
                        f"tables.{table}.{column} must not be a boolean", code="bad_export"
                    )
        cleaned[table] = rows
    return cleaned


def _existing_keys(
    conn: sqlite3.Connection,
    table: str,
    key_columns: list[str],
    rows: list[dict[str, Any]],
) -> set[tuple[Any, ...]]:
    """Which of ``rows``' primary keys already exist in ``table``.

    Only the keys the import document actually carries are looked
    up, in chunked ``IN`` queries over the key columns alone; the
    previous implementation materialised every primary key of every
    table into a Python set, so importing a handful of rows into a
    large house database cost a full scan of each table. Chunking
    keeps each query under SQLite's bound-variable limit however
    many rows the document holds. Call inside the import
    transaction so the answer cannot race another writer.
    """
    records.require_identifier(table, frozenset(EXPORT_TABLES), "table")
    for column in key_columns:
        records.require_identifier(column, frozenset(_columns(conn, table)), "column")
    keys = [_row_key(row, key_columns) for row in rows]
    existing: set[tuple[Any, ...]] = set()
    chunk_size = max(1, 900 // max(1, len(key_columns)))
    for start in range(0, len(keys), chunk_size):
        chunk = keys[start : start + chunk_size]
        if len(key_columns) == 1:
            placeholders = ", ".join("?" for _ in chunk)
            sql = f"SELECT {key_columns[0]} FROM {table} WHERE {key_columns[0]} IN ({placeholders})"
            params: list[Any] = [key[0] for key in chunk]
        else:
            columns = records.column_list(key_columns, frozenset(_columns(conn, table)))
            tuples = ", ".join("(" + ", ".join("?" for _ in key_columns) + ")" for _ in chunk)
            sql = f"SELECT {columns} FROM {table} WHERE ({columns}) IN (VALUES {tuples})"
            params = [value for key in chunk for value in key]
        for found in conn.execute(sql, params).fetchall():
            existing.add(tuple(found[column] for column in key_columns))
    return existing


def import_document(
    conn: sqlite3.Connection,
    actor: str,
    document: Any,
    *,
    on_conflict: str = "skip",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Import a validated export document in FK order, atomically.

    ``on_conflict='fail'`` refuses the whole import if any row id (or
    unique value) already exists; ``'skip'`` leaves existing rows alone
    and imports the rest. ``dry_run`` runs the same inserts and rolls
    them back, reporting exact counts and recording nothing.
    """
    if on_conflict not in CONFLICT_POLICIES:
        raise ValidationError(
            f"on_conflict must be one of: {', '.join(CONFLICT_POLICIES)}", code="bad_choice"
        )
    tables = _validate_document(conn, document)
    inserted: dict[str, int] = {}
    skipped: dict[str, int] = {}
    try:
        with mutate(conn):
            for table in EXPORT_TABLES:
                rows = tables[table]
                if not rows:
                    continue
                key_columns = _primary_key(conn, table)
                existing = _existing_keys(conn, table, key_columns, rows)
                columns = _columns(conn, table)
                for row in rows:
                    if _row_key(row, key_columns) in existing:
                        if on_conflict == "fail":
                            raise ConflictError(
                                f"{table} key {_row_key(row, key_columns)} already exists;"
                                " import refused",
                                code="import_conflict",
                            )
                        skipped[table] = skipped.get(table, 0) + 1
                        continue
                    present = [c for c in columns if c in row]
                    records.require_identifier(table, frozenset(EXPORT_TABLES), "table")
                    present_sql = records.column_list(present, frozenset(columns))
                    placeholders = ", ".join("?" for _ in present)
                    sql = f"INSERT INTO {table} ({present_sql}) VALUES ({placeholders})"
                    values = [row[c] for c in present]
                    if on_conflict == "skip":
                        conn.execute("SAVEPOINT import_row")
                        try:
                            conn.execute(sql, values)
                        except sqlite3.IntegrityError:
                            conn.execute("ROLLBACK TO import_row")
                            conn.execute("RELEASE import_row")
                            skipped[table] = skipped.get(table, 0) + 1
                            continue
                        conn.execute("RELEASE import_row")
                    else:
                        try:
                            conn.execute(sql, values)
                        except sqlite3.IntegrityError as exc:
                            raise ConflictError(
                                f"importing {table} key {_row_key(row, key_columns)}"
                                f" conflicts: {exc}",
                                code="import_conflict",
                            ) from None
                    inserted[table] = inserted.get(table, 0) + 1
            run_id = None
            if dry_run:
                raise _DryRunRollback
            run_id = _record_run(
                conn,
                actor,
                "import",
                counts=inserted,
                conflict_policy=on_conflict,
                detail={
                    "inserted": sum(inserted.values()),
                    "skipped": sum(skipped.values()),
                },
            )
    except _DryRunRollback:
        run_id = None
    return {
        "dry_run": dry_run,
        "on_conflict": on_conflict,
        "run_id": run_id,
        "inserted": inserted,
        "skipped": skipped,
        "inserted_total": sum(inserted.values()),
        "skipped_total": sum(skipped.values()),
    }


def import_from_file(
    conn: sqlite3.Connection,
    actor: str,
    path: Path,
    *,
    on_conflict: str = "skip",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Read an export JSON file and import it."""
    if not path.exists():
        raise ValidationError(f"import file {path} does not exist", code="file_not_found")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"cannot read import file {path}: {exc}", code="bad_export") from None
    result = import_document(conn, actor, document, on_conflict=on_conflict, dry_run=dry_run)
    result["path"] = str(path)
    return result


# ------------------------------------------------------------------- backup


def backup_database(conn: sqlite3.Connection, actor: str, path: Path) -> dict[str, Any]:
    """Copy the database to a fresh 0600 file and verify its integrity."""
    if path.exists():
        raise ConflictError(f"{path} already exists; backups never overwrite", code="file_exists")
    source_rows = conn.execute("PRAGMA database_list").fetchall()
    source = str(source_rows[0]["file"]) if source_rows else ""
    if source and Path(source).resolve() == path.resolve():
        raise ValidationError("backup path must differ from the live database", code="bad_backup")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    try:
        dest = sqlite3.connect(path, isolation_level=None)
        dest.row_factory = sqlite3.Row
        try:
            conn.backup(dest)
            check = dest.execute("PRAGMA integrity_check").fetchone()
            tables = dest.execute(
                "SELECT COUNT(*) AS n FROM sqlite_master WHERE type = 'table'"
            ).fetchone()
        finally:
            dest.close()
        if check is None or str(check[0]) != "ok":
            raise ValidationError(
                f"backup integrity check failed: {check[0] if check else 'no result'}",
                code="backup_corrupt",
            )
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    os.chmod(path, 0o600)
    size = path.stat().st_size
    with mutate(conn):
        run_id = _record_run(
            conn,
            actor,
            "backup",
            counts={},
            detail={"path": str(path), "bytes": size},
        )
    return {
        "path": str(path),
        "run_id": run_id,
        "bytes": size,
        "tables": int(tables["n"]),
        "integrity": "ok",
        "schema_version": SCHEMA_VERSION,
    }


# ------------------------------------------------------------------- digest


def digest(conn: sqlite3.Connection, *, as_of: str, days: int = 14) -> dict[str, Any]:
    """The morning report for the window starting ``as_of``.

    Upcoming performances and understaffed front of house look forward
    ``days`` days; overdue invoices are already due; licences and
    contracts listed expire inside the window.
    """
    start = parse_date(as_of, "as_of")
    bounded_int(days, "days", minimum=1, maximum=366)
    end = start + timedelta(days=days)
    performances = rows_list(
        conn.execute(
            """
            SELECT pf.id AS performance_id, pr.code AS production_code,
                   pr.title, pf.starts_at, pf.status, pf.capacity,
                   v.code AS venue_code, st.code AS stage_code
              FROM performances pf
              JOIN productions pr ON pr.id = pf.production_id
              JOIN stages st ON st.id = pf.stage_id
              JOIN venues v ON v.id = st.venue_id
             WHERE date(pf.starts_at) >= ? AND date(pf.starts_at) < ?
               AND pf.status IN ('scheduled', 'on_sale')
             ORDER BY pf.starts_at, pf.id
            """,
            (start.isoformat(), end.isoformat()),
        ).fetchall()
    )
    understaffed = [
        row
        for row in foh.understaffed(conn, as_of=f"{start.isoformat()}T00:00")
        if str(row["curtain"])[:10] < end.isoformat()
    ]
    overdue = rows_list(
        conn.execute(
            """
            SELECT code, payee_name, status, due_on,
                   total_cents - paid_cents AS balance_cents,
                   CAST(julianday(?) - julianday(due_on) AS INTEGER) AS days_overdue
              FROM invoices
             WHERE status IN ('issued', 'partially_paid', 'overdue')
               AND due_on IS NOT NULL AND due_on < ?
               AND total_cents > paid_cents
             ORDER BY due_on, code
            """,
            (start.isoformat(), start.isoformat()),
        ).fetchall()
    )
    licences = rows_list(
        conn.execute(
            """
            SELECT l.id AS licence_id, pr.code AS production_code,
                   lc.code AS licensor_code, l.kind, l.ends_on,
                   CAST(julianday(l.ends_on) - julianday(?) AS INTEGER) AS days_left
              FROM licences l
              JOIN productions pr ON pr.id = l.production_id
              JOIN licensors lc ON lc.id = l.licensor_id
             WHERE l.status = 'active' AND l.ends_on >= ? AND l.ends_on < ?
             ORDER BY l.ends_on, l.id
            """,
            (start.isoformat(), start.isoformat(), end.isoformat()),
        ).fetchall()
    )
    contracts = rows_list(
        conn.execute(
            """
            SELECT c.id AS contract_id, p.code AS person_code,
                   pr.code AS production_code, c.engagement, c.ends_on,
                   CAST(julianday(c.ends_on) - julianday(?) AS INTEGER) AS days_left
              FROM contracts c
              JOIN people p ON p.id = c.person_id
              JOIN productions pr ON pr.id = c.production_id
             WHERE c.status IN ('signed', 'active')
               AND c.ends_on >= ? AND c.ends_on < ?
             ORDER BY c.ends_on, c.id
            """,
            (start.isoformat(), start.isoformat(), end.isoformat()),
        ).fetchall()
    )
    legs = rows_list(
        conn.execute(
            """
            SELECT l.code, pr.code AS production_code, v.code AS venue_code,
                   l.starts_on, l.ends_on, l.status
              FROM tour_legs l
              JOIN productions pr ON pr.id = l.production_id
              JOIN venues v ON v.id = l.venue_id
             WHERE l.status IN ('planned', 'confirmed')
               AND l.starts_on >= ? AND l.starts_on < ?
             ORDER BY l.starts_on, l.code
            """,
            (start.isoformat(), end.isoformat()),
        ).fetchall()
    )
    return {
        "as_of": start.isoformat(),
        "days": days,
        "window_end": (end - timedelta(days=1)).isoformat(),
        "counts": {
            "performances": len(performances),
            "understaffed_foh": len(understaffed),
            "overdue_invoices": len(overdue),
            "expiring_licences": len(licences),
            "expiring_contracts": len(contracts),
            "tour_legs_starting": len(legs),
        },
        "overdue_balance_cents": sum(int(row["balance_cents"]) for row in overdue),
        "performances": performances,
        "understaffed_foh": understaffed,
        "overdue_invoices": overdue,
        "expiring_licences": licences,
        "expiring_contracts": contracts,
        "tour_legs_starting": legs,
    }


def today() -> str:
    """Today's date, for digest defaults."""
    return date.today().isoformat()


__all__ = [
    "CONFLICT_POLICIES",
    "EXCLUDED_TABLES",
    "EXPORT_TABLES",
    "FORMAT",
    "FORMAT_VERSION",
    "backup_database",
    "build_export",
    "digest",
    "export_to_file",
    "import_document",
    "import_from_file",
    "list_runs",
    "today",
]
