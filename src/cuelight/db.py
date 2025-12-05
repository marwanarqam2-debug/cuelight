"""SQLite storage: connection handling and append-only migrations.

Rules every domain module relies on:

* One database file, created with ``0600`` permissions.
* Foreign keys always on; rows come back as ``sqlite3.Row``.
* Migrations are append-only: a shipped migration never changes, new
  schema arrives as the next numbered migration, and any older database
  upgrades through every step in order.
* Every mutation runs inside ``BEGIN IMMEDIATE`` (see :func:`mutate`)
  together with its audit row, so state and history commit atomically.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from cuelight.errors import ValidationError

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE schema_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE audit_log (
            id INTEGER PRIMARY KEY,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            entity TEXT NOT NULL,
            entity_id INTEGER,
            detail TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_audit_entity ON audit_log (entity, entity_id);
        CREATE INDEX idx_audit_actor ON audit_log (actor, id);

        CREATE TABLE venues (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            city TEXT NOT NULL DEFAULT '',
            address TEXT NOT NULL DEFAULT '',
            timezone TEXT NOT NULL DEFAULT 'UTC',
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'dark', 'closed')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );

        CREATE TABLE stages (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            stage_type TEXT NOT NULL DEFAULT 'proscenium'
                CHECK (stage_type IN
                    ('proscenium', 'thrust', 'in_the_round', 'black_box', 'outdoor')),
            width_cm INTEGER NOT NULL DEFAULT 0 CHECK (width_cm >= 0),
            depth_cm INTEGER NOT NULL DEFAULT 0 CHECK (depth_cm >= 0),
            licensed_capacity INTEGER NOT NULL DEFAULT 0
                CHECK (licensed_capacity >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'retired')),
            UNIQUE (venue_id, code)
        );
        CREATE INDEX idx_stages_venue ON stages (venue_id);

        CREATE TABLE seating_sections (
            id INTEGER PRIMARY KEY,
            stage_id INTEGER NOT NULL REFERENCES stages (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'stalls'
                CHECK (kind IN ('stalls', 'circle', 'balcony', 'box', 'gallery',
                                'standing')),
            sort_order INTEGER NOT NULL DEFAULT 0,
            UNIQUE (stage_id, code)
        );
        CREATE INDEX idx_sections_stage ON seating_sections (stage_id);

        CREATE TABLE seats (
            id INTEGER PRIMARY KEY,
            section_id INTEGER NOT NULL REFERENCES seating_sections (id),
            row_label TEXT NOT NULL,
            seat_number INTEGER NOT NULL CHECK (seat_number >= 1),
            label TEXT NOT NULL,
            accessible INTEGER NOT NULL DEFAULT 0 CHECK (accessible IN (0, 1)),
            companion INTEGER NOT NULL DEFAULT 0 CHECK (companion IN (0, 1)),
            restricted_view INTEGER NOT NULL DEFAULT 0
                CHECK (restricted_view IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'available'
                CHECK (status IN ('available', 'out_of_service', 'removed')),
            UNIQUE (section_id, label)
        );
        CREATE INDEX idx_seats_section ON seats (section_id, status);
        """,
    ),
    (
        2,
        """
        CREATE TABLE seasons (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planning'
                CHECK (status IN ('planning', 'announced', 'active', 'closed')),
            CHECK (ends_on >= starts_on)
        );

        CREATE TABLE productions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            season_id INTEGER REFERENCES seasons (id),
            stage_id INTEGER REFERENCES stages (id),
            genre TEXT NOT NULL DEFAULT '',
            synopsis TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'approved', 'casting', 'rehearsing',
                                  'tech', 'previews', 'running', 'closed',
                                  'cancelled')),
            runtime_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (runtime_minutes >= 0),
            intervals INTEGER NOT NULL DEFAULT 0 CHECK (intervals >= 0),
            age_guidance TEXT NOT NULL DEFAULT '',
            opens_on TEXT,
            closes_on TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (closes_on IS NULL OR opens_on IS NULL OR closes_on >= opens_on)
        );
        CREATE INDEX idx_productions_season ON productions (season_id);
        CREATE INDEX idx_productions_stage ON productions (stage_id, status);

        CREATE TABLE acts (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            act_number INTEGER NOT NULL CHECK (act_number >= 1),
            title TEXT NOT NULL DEFAULT '',
            UNIQUE (production_id, act_number)
        );

        CREATE TABLE scenes (
            id INTEGER PRIMARY KEY,
            act_id INTEGER NOT NULL REFERENCES acts (id),
            scene_number INTEGER NOT NULL CHECK (scene_number >= 1),
            title TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            synopsis TEXT NOT NULL DEFAULT '',
            pages INTEGER NOT NULL DEFAULT 0 CHECK (pages >= 0),
            est_minutes INTEGER NOT NULL DEFAULT 0 CHECK (est_minutes >= 0),
            UNIQUE (act_id, scene_number)
        );
        CREATE INDEX idx_scenes_act ON scenes (act_id);

        CREATE TABLE roles (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            age_min INTEGER CHECK (age_min IS NULL OR age_min >= 0),
            age_max INTEGER CHECK (age_max IS NULL OR age_max >= 0),
            requires_singing INTEGER NOT NULL DEFAULT 0
                CHECK (requires_singing IN (0, 1)),
            requires_dancing INTEGER NOT NULL DEFAULT 0
                CHECK (requires_dancing IN (0, 1)),
            is_ensemble INTEGER NOT NULL DEFAULT 0 CHECK (is_ensemble IN (0, 1)),
            understudy_required INTEGER NOT NULL DEFAULT 0
                CHECK (understudy_required IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'cut')),
            UNIQUE (production_id, code),
            CHECK (age_max IS NULL OR age_min IS NULL OR age_max >= age_min)
        );
        CREATE INDEX idx_roles_production ON roles (production_id, status);
        """,
    ),
    (
        3,
        """
        CREATE TABLE people (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL DEFAULT '',
            disciplines TEXT NOT NULL DEFAULT '',
            union_member INTEGER NOT NULL DEFAULT 0 CHECK (union_member IN (0, 1)),
            agent_name TEXT NOT NULL DEFAULT '',
            agent_email TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );

        CREATE TABLE contracts (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL REFERENCES people (id),
            production_id INTEGER NOT NULL REFERENCES productions (id),
            engagement TEXT NOT NULL
                CHECK (engagement IN ('cast', 'crew', 'creative', 'musician',
                                      'front_of_house')),
            job_title TEXT NOT NULL DEFAULT '',
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            weekly_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (weekly_fee_cents >= 0),
            per_performance_cents INTEGER NOT NULL DEFAULT 0
                CHECK (per_performance_cents >= 0),
            exclusive INTEGER NOT NULL DEFAULT 0 CHECK (exclusive IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'offered', 'signed', 'active',
                                  'completed', 'terminated', 'declined')),
            CHECK (ends_on >= starts_on)
        );
        CREATE INDEX idx_contracts_person ON contracts (person_id, status);
        CREATE INDEX idx_contracts_production ON contracts (production_id, status);

        CREATE TABLE casting (
            id INTEGER PRIMARY KEY,
            role_id INTEGER NOT NULL REFERENCES roles (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            kind TEXT NOT NULL DEFAULT 'principal'
                CHECK (kind IN ('principal', 'understudy', 'alternate', 'swing')),
            status TEXT NOT NULL DEFAULT 'offered'
                CHECK (status IN ('offered', 'confirmed', 'declined', 'withdrawn')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_casting_role ON casting (role_id, status);
        CREATE INDEX idx_casting_person ON casting (person_id, status);

        CREATE TABLE unavailability (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL REFERENCES people (id),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on)
        );
        CREATE INDEX idx_unavailability_person ON unavailability (person_id);
        """,
    ),
    (
        4,
        """
        CREATE TABLE rehearsal_rooms (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            capacity INTEGER NOT NULL DEFAULT 0 CHECK (capacity >= 0),
            has_piano INTEGER NOT NULL DEFAULT 0 CHECK (has_piano IN (0, 1)),
            has_mirrors INTEGER NOT NULL DEFAULT 0 CHECK (has_mirrors IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'retired')),
            UNIQUE (venue_id, code)
        );
        CREATE INDEX idx_rooms_venue ON rehearsal_rooms (venue_id, status);

        CREATE TABLE rehearsals (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            stage_id INTEGER REFERENCES stages (id),
            room_id INTEGER REFERENCES rehearsal_rooms (id),
            kind TEXT NOT NULL DEFAULT 'blocking'
                CHECK (kind IN ('table_read', 'blocking', 'music', 'dance',
                                'fight', 'tech', 'dress', 'understudy',
                                'notes')),
            title TEXT NOT NULL DEFAULT '',
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            call_minutes_before INTEGER NOT NULL DEFAULT 30
                CHECK (call_minutes_before >= 0),
            act_number INTEGER CHECK (act_number IS NULL OR act_number >= 1),
            scene_number INTEGER
                CHECK (scene_number IS NULL OR scene_number >= 1),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'confirmed', 'completed',
                                  'cancelled')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (ends_at > starts_at),
            CHECK (stage_id IS NOT NULL OR room_id IS NOT NULL),
            CHECK (scene_number IS NULL OR act_number IS NOT NULL)
        );
        CREATE INDEX idx_rehearsals_production
            ON rehearsals (production_id, starts_at);
        CREATE INDEX idx_rehearsals_stage ON rehearsals (stage_id, starts_at);
        CREATE INDEX idx_rehearsals_room ON rehearsals (room_id, starts_at);

        CREATE TABLE rehearsal_calls (
            id INTEGER PRIMARY KEY,
            rehearsal_id INTEGER NOT NULL REFERENCES rehearsals (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            call_minutes_before INTEGER NOT NULL DEFAULT 30
                CHECK (call_minutes_before >= 0),
            call_at TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            attendance TEXT NOT NULL DEFAULT 'called'
                CHECK (attendance IN ('called', 'confirmed', 'declined',
                                      'present', 'late', 'absent', 'excused')),
            arrived_at TEXT,
            UNIQUE (rehearsal_id, person_id)
        );
        CREATE INDEX idx_calls_person ON rehearsal_calls (person_id, call_at);
        CREATE INDEX idx_calls_rehearsal
            ON rehearsal_calls (rehearsal_id, attendance);
        """,
    ),
    (
        5,
        """
        CREATE TABLE performances (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            stage_id INTEGER NOT NULL REFERENCES stages (id),
            starts_at TEXT NOT NULL,
            doors_minutes_before INTEGER NOT NULL DEFAULT 45
                CHECK (doors_minutes_before >= 0),
            kind TEXT NOT NULL DEFAULT 'regular'
                CHECK (kind IN ('preview', 'regular', 'matinee', 'opening',
                                'press', 'charity', 'relaxed')),
            capacity INTEGER NOT NULL DEFAULT 0 CHECK (capacity >= 0),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'on_sale', 'performed',
                                  'cancelled', 'postponed')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            UNIQUE (production_id, starts_at)
        );
        CREATE INDEX idx_performances_production
            ON performances (production_id, starts_at);
        CREATE INDEX idx_performances_stage
            ON performances (stage_id, starts_at);

        CREATE TABLE ticket_classes (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
            section_id INTEGER REFERENCES seating_sections (id),
            max_per_order INTEGER NOT NULL DEFAULT 0
                CHECK (max_per_order >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            UNIQUE (production_id, code)
        );
        CREATE INDEX idx_ticket_classes_production
            ON ticket_classes (production_id, status);

        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            buyer_name TEXT NOT NULL,
            buyer_email TEXT NOT NULL DEFAULT '',
            channel TEXT NOT NULL DEFAULT 'box_office'
                CHECK (channel IN ('box_office', 'online', 'phone', 'group',
                                   'comp')),
            group_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'completed', 'partially_refunded',
                                  'refunded', 'exchanged', 'cancelled')),
            subtotal_cents INTEGER NOT NULL DEFAULT 0,
            discount_cents INTEGER NOT NULL DEFAULT 0,
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            total_cents INTEGER NOT NULL DEFAULT 0,
            refunded_cents INTEGER NOT NULL DEFAULT 0,
            exchanged_from_order_id INTEGER REFERENCES orders (id),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_orders_performance ON orders (performance_id, status);

        CREATE TABLE tickets (
            id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL REFERENCES orders (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            seat_id INTEGER NOT NULL REFERENCES seats (id),
            ticket_class_id INTEGER NOT NULL REFERENCES ticket_classes (id),
            price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
            discount_cents INTEGER NOT NULL DEFAULT 0
                CHECK (discount_cents >= 0),
            status TEXT NOT NULL DEFAULT 'sold'
                CHECK (status IN ('held', 'sold', 'refunded', 'exchanged',
                                  'expired', 'void')),
            hold_expires_at TEXT,
            holder_name TEXT NOT NULL DEFAULT '',
            refunded_cents INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_tickets_performance
            ON tickets (performance_id, status);
        CREATE INDEX idx_tickets_order ON tickets (order_id, status);
        CREATE UNIQUE INDEX idx_tickets_live_seat
            ON tickets (performance_id, seat_id)
            WHERE status IN ('held', 'sold');
        """,
    ),
    (
        6,
        """
        CREATE TABLE stock_items (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL CHECK (kind IN ('prop', 'costume')),
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT '',
            size_label TEXT NOT NULL DEFAULT '',
            chest_cm INTEGER CHECK (chest_cm IS NULL OR chest_cm >= 0),
            waist_cm INTEGER CHECK (waist_cm IS NULL OR waist_cm >= 0),
            hip_cm INTEGER CHECK (hip_cm IS NULL OR hip_cm >= 0),
            inseam_cm INTEGER CHECK (inseam_cm IS NULL OR inseam_cm >= 0),
            condition TEXT NOT NULL DEFAULT 'good'
                CHECK (condition IN ('excellent', 'good', 'fair', 'damaged')),
            status TEXT NOT NULL DEFAULT 'available'
                CHECK (status IN ('available', 'assigned', 'fitting',
                                  'laundry', 'maintenance', 'checked_out',
                                  'lost', 'retired')),
            replacement_value_cents INTEGER NOT NULL DEFAULT 0
                CHECK (replacement_value_cents >= 0),
            location TEXT NOT NULL DEFAULT '',
            wears_since_laundry INTEGER NOT NULL DEFAULT 0
                CHECK (wears_since_laundry >= 0),
            laundry_after_wears INTEGER NOT NULL DEFAULT 3
                CHECK (laundry_after_wears >= 1),
            last_laundered_on TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_stock_kind_status ON stock_items (kind, status);

        CREATE TABLE stock_assignments (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES stock_items (id),
            production_id INTEGER NOT NULL REFERENCES productions (id),
            role_id INTEGER REFERENCES roles (id),
            person_id INTEGER REFERENCES people (id),
            assigned_on TEXT NOT NULL,
            due_back_on TEXT,
            returned_on TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'returned')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (due_back_on IS NULL OR due_back_on >= assigned_on),
            CHECK (returned_on IS NULL OR returned_on >= assigned_on)
        );
        CREATE INDEX idx_assignments_item ON stock_assignments (item_id, status);
        CREATE INDEX idx_assignments_production
            ON stock_assignments (production_id, status);
        CREATE UNIQUE INDEX idx_assignments_one_active
            ON stock_assignments (item_id) WHERE status = 'active';

        CREATE TABLE fittings (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES stock_items (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            production_id INTEGER REFERENCES productions (id),
            scheduled_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'cancelled',
                                  'no_show')),
            chest_cm INTEGER CHECK (chest_cm IS NULL OR chest_cm >= 0),
            waist_cm INTEGER CHECK (waist_cm IS NULL OR waist_cm >= 0),
            hip_cm INTEGER CHECK (hip_cm IS NULL OR hip_cm >= 0),
            fit_result TEXT
                CHECK (fit_result IS NULL OR fit_result IN
                    ('perfect', 'alteration_needed', 'too_small', 'too_large')),
            alteration_notes TEXT NOT NULL DEFAULT '',
            alteration_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (alteration_cost_cents >= 0),
            completed_at TEXT
        );
        CREATE INDEX idx_fittings_item ON fittings (item_id, status);
        CREATE INDEX idx_fittings_person ON fittings (person_id, scheduled_at);

        CREATE TABLE care_events (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES stock_items (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('laundry', 'repair', 'alteration', 'cleaning',
                                'inspection')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'done', 'cancelled')),
            started_on TEXT NOT NULL,
            finished_on TEXT,
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            condition_after TEXT
                CHECK (condition_after IS NULL OR condition_after IN
                    ('excellent', 'good', 'fair', 'damaged')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (finished_on IS NULL OR finished_on >= started_on)
        );
        CREATE INDEX idx_care_item ON care_events (item_id, status);

        CREATE TABLE stock_checkouts (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES stock_items (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            person_id INTEGER REFERENCES people (id),
            checked_out_at TEXT NOT NULL,
            due_back_at TEXT NOT NULL,
            returned_at TEXT,
            condition_on_return TEXT
                CHECK (condition_on_return IS NULL OR condition_on_return IN
                    ('excellent', 'good', 'fair', 'damaged', 'lost')),
            charge_cents INTEGER NOT NULL DEFAULT 0 CHECK (charge_cents >= 0),
            status TEXT NOT NULL DEFAULT 'out'
                CHECK (status IN ('out', 'returned', 'lost')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (due_back_at >= checked_out_at)
        );
        CREATE INDEX idx_checkouts_item ON stock_checkouts (item_id, status);
        CREATE INDEX idx_checkouts_performance
            ON stock_checkouts (performance_id, status);
        CREATE UNIQUE INDEX idx_checkouts_one_out
            ON stock_checkouts (item_id) WHERE status = 'out';
        """,
    ),
    (
        7,
        """
        CREATE TABLE cue_lists (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            department TEXT NOT NULL
                CHECK (department IN ('lighting', 'sound', 'fly', 'stage',
                                      'video', 'automation', 'pyro')),
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'locked', 'archived')),
            revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            UNIQUE (production_id, department, name)
        );
        CREATE INDEX idx_cue_lists_production
            ON cue_lists (production_id, department, status);

        CREATE TABLE cues (
            id INTEGER PRIMARY KEY,
            cue_list_id INTEGER NOT NULL REFERENCES cue_lists (id),
            number_tenths INTEGER NOT NULL CHECK (number_tenths >= 1),
            label TEXT NOT NULL,
            act_number INTEGER CHECK (act_number IS NULL OR act_number >= 1),
            scene_number INTEGER
                CHECK (scene_number IS NULL OR scene_number >= 1),
            trigger_kind TEXT NOT NULL DEFAULT 'manual'
                CHECK (trigger_kind IN ('manual', 'auto_follow', 'timecode')),
            follow_seconds INTEGER NOT NULL DEFAULT 0
                CHECK (follow_seconds >= 0),
            timecode TEXT NOT NULL DEFAULT '',
            fade_seconds INTEGER NOT NULL DEFAULT 0 CHECK (fade_seconds >= 0),
            warn_seconds INTEGER NOT NULL DEFAULT 30 CHECK (warn_seconds >= 0),
            standby_text TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'cut')),
            CHECK (scene_number IS NULL OR act_number IS NOT NULL),
            CHECK (trigger_kind != 'auto_follow' OR follow_seconds > 0),
            CHECK (trigger_kind != 'timecode' OR timecode != '')
        );
        CREATE INDEX idx_cues_list ON cues (cue_list_id, status, number_tenths);
        CREATE UNIQUE INDEX idx_cues_live_number
            ON cues (cue_list_id, number_tenths) WHERE status = 'active';

        CREATE TABLE cue_executions (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            cue_id INTEGER NOT NULL REFERENCES cues (id),
            executed_at TEXT NOT NULL,
            result TEXT NOT NULL DEFAULT 'go'
                CHECK (result IN ('go', 'late', 'missed', 'held')),
            called_by TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            UNIQUE (performance_id, cue_id)
        );
        CREATE INDEX idx_cue_exec_performance
            ON cue_executions (performance_id, result);
        CREATE INDEX idx_cue_exec_cue ON cue_executions (cue_id);
        """,
    ),
    (
        8,
        """
        CREATE TABLE licensors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'estate'
                CHECK (kind IN ('author', 'estate', 'publisher', 'agency',
                                'composer', 'choreographer', 'designer')),
            email TEXT NOT NULL DEFAULT '',
            agent_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );

        CREATE TABLE licences (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            licensor_id INTEGER NOT NULL REFERENCES licensors (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('play', 'musical_book', 'music', 'lyrics',
                                'choreography', 'design', 'translation')),
            territory TEXT NOT NULL DEFAULT '',
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            royalty_bp INTEGER NOT NULL DEFAULT 0
                CHECK (royalty_bp BETWEEN 0 AND 10000),
            minimum_per_performance_cents INTEGER NOT NULL DEFAULT 0
                CHECK (minimum_per_performance_cents >= 0),
            advance_cents INTEGER NOT NULL DEFAULT 0 CHECK (advance_cents >= 0),
            max_performances INTEGER
                CHECK (max_performances IS NULL OR max_performances >= 1),
            exclusive INTEGER NOT NULL DEFAULT 1 CHECK (exclusive IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'active', 'expired', 'terminated')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on)
        );
        CREATE INDEX idx_licences_production
            ON licences (production_id, kind, status);
        CREATE INDEX idx_licences_licensor ON licences (licensor_id, status);

        CREATE TABLE royalty_statements (
            id INTEGER PRIMARY KEY,
            licence_id INTEGER NOT NULL REFERENCES licences (id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'issued', 'paid', 'void')),
            performances_count INTEGER NOT NULL DEFAULT 0
                CHECK (performances_count >= 0),
            gross_cents INTEGER NOT NULL DEFAULT 0,
            royalty_cents INTEGER NOT NULL DEFAULT 0,
            minimum_applied_count INTEGER NOT NULL DEFAULT 0
                CHECK (minimum_applied_count >= 0),
            advance_recouped_cents INTEGER NOT NULL DEFAULT 0
                CHECK (advance_recouped_cents >= 0),
            amount_due_cents INTEGER NOT NULL DEFAULT 0
                CHECK (amount_due_cents >= 0),
            issued_on TEXT,
            due_on TEXT,
            CHECK (period_end >= period_start)
        );
        CREATE INDEX idx_statements_licence
            ON royalty_statements (licence_id, status, period_start);

        CREATE TABLE royalty_statement_lines (
            id INTEGER PRIMARY KEY,
            statement_id INTEGER NOT NULL REFERENCES royalty_statements (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            gross_cents INTEGER NOT NULL DEFAULT 0,
            royalty_cents INTEGER NOT NULL DEFAULT 0,
            minimum_applied INTEGER NOT NULL DEFAULT 0
                CHECK (minimum_applied IN (0, 1)),
            UNIQUE (statement_id, performance_id)
        );
        CREATE INDEX idx_statement_lines_statement
            ON royalty_statement_lines (statement_id);

        CREATE TABLE royalty_payments (
            id INTEGER PRIMARY KEY,
            statement_id INTEGER NOT NULL REFERENCES royalty_statements (id),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            paid_on TEXT NOT NULL,
            method TEXT NOT NULL DEFAULT 'transfer'
                CHECK (method IN ('transfer', 'cheque', 'cash', 'card')),
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_royalty_payments_statement
            ON royalty_payments (statement_id);
        """,
    ),
    (
        9,
        """
        CREATE TABLE subscription_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('flex_pass', 'fixed_series', 'membership')),
            season_id INTEGER REFERENCES seasons (id),
            price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
            credits INTEGER NOT NULL DEFAULT 0 CHECK (credits >= 0),
            discount_bp INTEGER NOT NULL DEFAULT 0
                CHECK (discount_bp BETWEEN 0 AND 10000),
            max_per_performance INTEGER NOT NULL DEFAULT 0
                CHECK (max_per_performance >= 0),
            valid_from TEXT NOT NULL,
            valid_to TEXT NOT NULL,
            transferable INTEGER NOT NULL DEFAULT 0
                CHECK (transferable IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            CHECK (valid_to >= valid_from),
            CHECK (kind = 'membership' OR credits > 0)
        );
        CREATE INDEX idx_plans_season ON subscription_plans (season_id, status);

        CREATE TABLE subscribers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plan_id INTEGER NOT NULL REFERENCES subscription_plans (id),
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'expired', 'cancelled')),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            credits_total INTEGER NOT NULL DEFAULT 0 CHECK (credits_total >= 0),
            credits_used INTEGER NOT NULL DEFAULT 0 CHECK (credits_used >= 0),
            paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
            renewals INTEGER NOT NULL DEFAULT 0 CHECK (renewals >= 0),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (ends_on >= starts_on),
            CHECK (credits_used <= credits_total)
        );
        CREATE INDEX idx_subscribers_plan ON subscribers (plan_id, status);
        CREATE INDEX idx_subscribers_email ON subscribers (email, status);

        CREATE TABLE credit_redemptions (
            id INTEGER PRIMARY KEY,
            subscriber_id INTEGER NOT NULL REFERENCES subscribers (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            order_id INTEGER REFERENCES orders (id),
            seats INTEGER NOT NULL CHECK (seats >= 1),
            redeemed_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'redeemed'
                CHECK (status IN ('redeemed', 'cancelled', 'attended', 'no_show')),
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_redemptions_subscriber
            ON credit_redemptions (subscriber_id, status);
        CREATE INDEX idx_redemptions_performance
            ON credit_redemptions (performance_id, status);

        CREATE TABLE subscription_renewals (
            id INTEGER PRIMARY KEY,
            subscriber_id INTEGER NOT NULL REFERENCES subscribers (id),
            renewed_on TEXT NOT NULL,
            previous_ends_on TEXT NOT NULL,
            new_ends_on TEXT NOT NULL,
            credits_added INTEGER NOT NULL DEFAULT 0 CHECK (credits_added >= 0),
            amount_cents INTEGER NOT NULL DEFAULT 0 CHECK (amount_cents >= 0)
        );
        CREATE INDEX idx_renewals_subscriber
            ON subscription_renewals (subscriber_id);
        """,
    ),
    (
        10,
        """
        CREATE TABLE show_reports (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL UNIQUE REFERENCES performances (id),
            filed_by_person_id INTEGER REFERENCES people (id),
            house_open_at TEXT,
            curtain_up_at TEXT,
            interval_start_at TEXT,
            interval_end_at TEXT,
            curtain_down_at TEXT,
            audience_count INTEGER NOT NULL DEFAULT 0
                CHECK (audience_count >= 0),
            latecomers INTEGER NOT NULL DEFAULT 0 CHECK (latecomers >= 0),
            walkouts INTEGER NOT NULL DEFAULT 0 CHECK (walkouts >= 0),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'filed')),
            summary TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            filed_at TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK ((interval_start_at IS NULL) = (interval_end_at IS NULL)),
            CHECK (house_open_at IS NULL OR curtain_up_at IS NULL
                   OR house_open_at <= curtain_up_at),
            CHECK (curtain_up_at IS NULL OR interval_start_at IS NULL
                   OR curtain_up_at <= interval_start_at),
            CHECK (interval_start_at IS NULL OR interval_end_at IS NULL
                   OR interval_start_at <= interval_end_at),
            CHECK (interval_end_at IS NULL OR curtain_down_at IS NULL
                   OR interval_end_at <= curtain_down_at),
            CHECK (curtain_up_at IS NULL OR curtain_down_at IS NULL
                   OR curtain_up_at <= curtain_down_at),
            CHECK (status = 'draft' OR filed_at IS NOT NULL)
        );
        CREATE INDEX idx_show_reports_status ON show_reports (status);

        CREATE TABLE show_incidents (
            id INTEGER PRIMARY KEY,
            report_id INTEGER NOT NULL REFERENCES show_reports (id),
            occurred_at TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('technical', 'medical', 'audience',
                                    'safety', 'performance', 'other')),
            severity TEXT NOT NULL DEFAULT 'minor'
                CHECK (severity IN ('minor', 'major', 'critical')),
            description TEXT NOT NULL,
            action_taken TEXT NOT NULL DEFAULT '',
            resolved_at TEXT,
            follow_up_required INTEGER NOT NULL DEFAULT 0
                CHECK (follow_up_required IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'resolved')),
            CHECK (resolved_at IS NULL OR resolved_at >= occurred_at),
            CHECK ((status = 'resolved') = (resolved_at IS NOT NULL)),
            CHECK (severity != 'critical' OR follow_up_required = 1)
        );
        CREATE INDEX idx_incidents_report
            ON show_incidents (report_id, status, severity);

        CREATE TABLE performance_calls (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            call_kind TEXT NOT NULL
                CHECK (call_kind IN ('cast', 'crew', 'foh', 'musician')),
            call_at TEXT NOT NULL,
            sign_in_at TEXT,
            sign_out_at TEXT,
            status TEXT NOT NULL DEFAULT 'expected'
                CHECK (status IN ('expected', 'signed_in', 'late',
                                  'absent', 'excused')),
            note TEXT NOT NULL DEFAULT '',
            UNIQUE (performance_id, person_id, call_kind),
            CHECK (sign_out_at IS NULL OR sign_in_at IS NOT NULL),
            CHECK (sign_out_at IS NULL OR sign_out_at > sign_in_at),
            CHECK (status NOT IN ('signed_in', 'late') OR sign_in_at IS NOT NULL)
        );
        CREATE INDEX idx_perf_calls_performance
            ON performance_calls (performance_id, call_kind, status);
        CREATE INDEX idx_perf_calls_person
            ON performance_calls (person_id, status);
        """,
    ),
    (
        11,
        """
        CREATE TABLE foh_shifts (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            role TEXT NOT NULL
                CHECK (role IN ('usher', 'box_office', 'bar', 'programmes',
                                'cloakroom', 'house_manager', 'access_host')),
            needed_count INTEGER NOT NULL DEFAULT 1 CHECK (needed_count >= 1),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            hourly_rate_cents INTEGER NOT NULL DEFAULT 0
                CHECK (hourly_rate_cents >= 0),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'filled', 'closed', 'cancelled')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_at > starts_at),
            CHECK (role != 'house_manager' OR needed_count = 1)
        );
        CREATE INDEX idx_foh_shifts_performance
            ON foh_shifts (performance_id, role, status);
        CREATE INDEX idx_foh_shifts_window ON foh_shifts (starts_at, ends_at);

        CREATE TABLE foh_assignments (
            id INTEGER PRIMARY KEY,
            shift_id INTEGER NOT NULL REFERENCES foh_shifts (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            status TEXT NOT NULL DEFAULT 'assigned'
                CHECK (status IN ('assigned', 'confirmed', 'declined',
                                  'completed', 'no_show')),
            hours_worked_minutes INTEGER
                CHECK (hours_worked_minutes IS NULL OR hours_worked_minutes >= 0),
            pay_cents INTEGER NOT NULL DEFAULT 0 CHECK (pay_cents >= 0),
            note TEXT NOT NULL DEFAULT '',
            UNIQUE (shift_id, person_id),
            CHECK (status != 'completed' OR hours_worked_minutes IS NOT NULL)
        );
        CREATE INDEX idx_foh_assignments_shift
            ON foh_assignments (shift_id, status);
        CREATE INDEX idx_foh_assignments_person
            ON foh_assignments (person_id, status);
        """,
    ),
    (
        12,
        """
        CREATE TABLE budgets (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved', 'locked', 'closed')),
            contingency_bp INTEGER NOT NULL DEFAULT 0
                CHECK (contingency_bp BETWEEN 0 AND 10000),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_budgets_production ON budgets (production_id, status);

        CREATE TABLE budget_lines (
            id INTEGER PRIMARY KEY,
            budget_id INTEGER NOT NULL REFERENCES budgets (id),
            category TEXT NOT NULL
                CHECK (category IN ('cast_fees', 'crew_fees', 'venue', 'set',
                                    'costume', 'props', 'lighting', 'sound',
                                    'marketing', 'royalties', 'other')),
            description TEXT NOT NULL DEFAULT '',
            planned_cents INTEGER NOT NULL DEFAULT 0 CHECK (planned_cents >= 0),
            committed_cents INTEGER NOT NULL DEFAULT 0
                CHECK (committed_cents >= 0),
            actual_cents INTEGER NOT NULL DEFAULT 0 CHECK (actual_cents >= 0)
        );
        CREATE INDEX idx_budget_lines_budget
            ON budget_lines (budget_id, category);

        CREATE TABLE invoices (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            budget_id INTEGER REFERENCES budgets (id),
            production_id INTEGER REFERENCES productions (id),
            payee_name TEXT NOT NULL,
            payee_email TEXT NOT NULL DEFAULT '',
            issued_on TEXT,
            due_on TEXT,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'issued', 'partially_paid',
                                  'paid', 'overdue', 'void')),
            tax_bp INTEGER NOT NULL DEFAULT 0
                CHECK (tax_bp BETWEEN 0 AND 10000),
            subtotal_cents INTEGER NOT NULL DEFAULT 0
                CHECK (subtotal_cents >= 0),
            tax_cents INTEGER NOT NULL DEFAULT 0 CHECK (tax_cents >= 0),
            total_cents INTEGER NOT NULL DEFAULT 0 CHECK (total_cents >= 0),
            paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (paid_cents <= total_cents),
            CHECK (issued_on IS NULL OR due_on IS NULL OR due_on >= issued_on),
            CHECK (status = 'draft' OR status = 'void' OR issued_on IS NOT NULL)
        );
        CREATE INDEX idx_invoices_status ON invoices (status, due_on);
        CREATE INDEX idx_invoices_budget ON invoices (budget_id, status);
        CREATE INDEX idx_invoices_production ON invoices (production_id, status);

        CREATE TABLE invoice_lines (
            id INTEGER PRIMARY KEY,
            invoice_id INTEGER NOT NULL REFERENCES invoices (id),
            budget_line_id INTEGER REFERENCES budget_lines (id),
            description TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
            unit_cents INTEGER NOT NULL CHECK (unit_cents >= 0),
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
            actual_posted INTEGER NOT NULL DEFAULT 0
                CHECK (actual_posted IN (0, 1)),
            CHECK (amount_cents = quantity * unit_cents)
        );
        CREATE INDEX idx_invoice_lines_invoice ON invoice_lines (invoice_id);
        CREATE INDEX idx_invoice_lines_budget_line
            ON invoice_lines (budget_line_id);

        CREATE TABLE invoice_payments (
            id INTEGER PRIMARY KEY,
            invoice_id INTEGER NOT NULL REFERENCES invoices (id),
            paid_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            method TEXT NOT NULL DEFAULT 'transfer'
                CHECK (method IN ('transfer', 'cheque', 'cash', 'card')),
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_invoice_payments_invoice
            ON invoice_payments (invoice_id, paid_on);
        """,
    ),
    (
        13,
        """
        CREATE TABLE tour_legs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'confirmed', 'completed',
                                  'cancelled')),
            company_capacity INTEGER NOT NULL DEFAULT 0
                CHECK (company_capacity >= 0),
            venue_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (venue_fee_cents >= 0),
            guarantee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (guarantee_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (ends_on >= starts_on)
        );
        CREATE INDEX idx_tour_legs_production
            ON tour_legs (production_id, starts_on, status);
        CREATE INDEX idx_tour_legs_venue ON tour_legs (venue_id, starts_on);

        CREATE TABLE freight_shipments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            from_venue_id INTEGER NOT NULL REFERENCES venues (id),
            to_venue_id INTEGER NOT NULL REFERENCES venues (id),
            from_leg_id INTEGER REFERENCES tour_legs (id),
            to_leg_id INTEGER REFERENCES tour_legs (id),
            carrier TEXT NOT NULL DEFAULT '',
            ship_on TEXT NOT NULL,
            arrive_by TEXT,
            shipped_on TEXT,
            delivered_on TEXT,
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'booked', 'in_transit',
                                  'delivered', 'cancelled')),
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (from_venue_id != to_venue_id),
            CHECK (arrive_by IS NULL OR arrive_by >= ship_on),
            CHECK (shipped_on IS NULL OR shipped_on >= ship_on),
            CHECK (delivered_on IS NULL OR shipped_on IS NOT NULL),
            CHECK (delivered_on IS NULL OR delivered_on >= shipped_on),
            CHECK (status != 'delivered' OR delivered_on IS NOT NULL),
            CHECK (status != 'in_transit' OR shipped_on IS NOT NULL)
        );
        CREATE INDEX idx_freight_production
            ON freight_shipments (production_id, status, ship_on);
        CREATE INDEX idx_freight_to_leg ON freight_shipments (to_leg_id, status);
        CREATE INDEX idx_freight_from_leg
            ON freight_shipments (from_leg_id, status);

        CREATE TABLE freight_items (
            id INTEGER PRIMARY KEY,
            shipment_id INTEGER NOT NULL REFERENCES freight_shipments (id),
            description TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'set'
                CHECK (category IN ('set', 'props', 'costume', 'lighting',
                                    'sound', 'backline', 'other')),
            quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
            weight_grams INTEGER NOT NULL DEFAULT 0 CHECK (weight_grams >= 0),
            volume_litres INTEGER NOT NULL DEFAULT 0 CHECK (volume_litres >= 0),
            fragile INTEGER NOT NULL DEFAULT 0 CHECK (fragile IN (0, 1))
        );
        CREATE INDEX idx_freight_items_shipment ON freight_items (shipment_id);

        CREATE TABLE tour_roster (
            id INTEGER PRIMARY KEY,
            leg_id INTEGER NOT NULL REFERENCES tour_legs (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            role TEXT NOT NULL DEFAULT 'cast'
                CHECK (role IN ('cast', 'crew', 'creative', 'musician',
                                'front_of_house', 'company_manager')),
            status TEXT NOT NULL DEFAULT 'invited'
                CHECK (status IN ('invited', 'confirmed', 'declined',
                                  'withdrawn')),
            daily_allowance_cents INTEGER NOT NULL DEFAULT 0
                CHECK (daily_allowance_cents >= 0),
            accommodation TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            UNIQUE (leg_id, person_id)
        );
        CREATE INDEX idx_tour_roster_leg ON tour_roster (leg_id, status);
        CREATE INDEX idx_tour_roster_person ON tour_roster (person_id, status);
        """,
    ),
    (
        14,
        """
        CREATE TABLE data_transfer_runs (
            id INTEGER PRIMARY KEY,
            kind TEXT NOT NULL CHECK (kind IN ('export', 'import', 'backup')),
            actor TEXT NOT NULL,
            format_version INTEGER NOT NULL DEFAULT 1 CHECK (format_version >= 1),
            schema_version INTEGER NOT NULL CHECK (schema_version >= 1),
            conflict_policy TEXT
                CHECK (conflict_policy IS NULL
                       OR conflict_policy IN ('skip', 'fail')),
            dry_run INTEGER NOT NULL DEFAULT 0 CHECK (dry_run IN (0, 1)),
            table_counts TEXT NOT NULL DEFAULT '{}',
            detail TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_transfer_runs_kind
            ON data_transfer_runs (kind, created_at);
        """,
    ),
    (
        15,
        """
        CREATE TABLE risk_assessments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            production_id INTEGER REFERENCES productions (id),
            venue_id INTEGER REFERENCES venues (id),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'in_review', 'approved',
                                  'rejected', 'superseded', 'expired')),
            assessor_name TEXT NOT NULL DEFAULT '',
            review_due_on TEXT,
            approved_on TEXT,
            approved_by TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (production_id IS NOT NULL OR venue_id IS NOT NULL)
        );
        CREATE INDEX idx_risk_assessments_status
            ON risk_assessments (status, review_due_on);
        CREATE INDEX idx_risk_assessments_production
            ON risk_assessments (production_id, status);
        CREATE INDEX idx_risk_assessments_venue
            ON risk_assessments (venue_id, status);

        CREATE TABLE hazards (
            id INTEGER PRIMARY KEY,
            assessment_id INTEGER NOT NULL REFERENCES risk_assessments (id),
            category TEXT NOT NULL
                CHECK (category IN ('fire', 'rigging', 'electrical',
                                    'working_at_height', 'pyrotechnics',
                                    'crowd', 'manual_handling', 'other')),
            description TEXT NOT NULL,
            who_at_risk TEXT NOT NULL DEFAULT '',
            likelihood INTEGER NOT NULL CHECK (likelihood BETWEEN 1 AND 5),
            severity INTEGER NOT NULL CHECK (severity BETWEEN 1 AND 5),
            controls TEXT NOT NULL DEFAULT '',
            residual_likelihood INTEGER
                CHECK (residual_likelihood IS NULL
                       OR residual_likelihood BETWEEN 1 AND 5),
            residual_severity INTEGER
                CHECK (residual_severity IS NULL
                       OR residual_severity BETWEEN 1 AND 5),
            owner_person_id INTEGER REFERENCES people (id),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'mitigated', 'accepted', 'closed')),
            acceptance_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK ((residual_likelihood IS NULL) = (residual_severity IS NULL)),
            CHECK (residual_likelihood IS NULL
                   OR residual_likelihood <= likelihood),
            CHECK (residual_severity IS NULL OR residual_severity <= severity)
        );
        CREATE INDEX idx_hazards_assessment ON hazards (assessment_id, status);
        CREATE INDEX idx_hazards_owner ON hazards (owner_person_id, status);

        CREATE TABLE corrective_actions (
            id INTEGER PRIMARY KEY,
            hazard_id INTEGER NOT NULL REFERENCES hazards (id),
            description TEXT NOT NULL,
            assignee_person_id INTEGER REFERENCES people (id),
            priority TEXT NOT NULL DEFAULT 'medium'
                CHECK (priority IN ('low', 'medium', 'high', 'critical')),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'in_progress', 'done', 'verified',
                                  'cancelled')),
            completed_on TEXT,
            completed_by TEXT NOT NULL DEFAULT '',
            completion_note TEXT NOT NULL DEFAULT '',
            verified_on TEXT,
            verified_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (status NOT IN ('done', 'verified')
                   OR (completed_on IS NOT NULL AND completion_note != '')),
            CHECK (status != 'verified'
                   OR (verified_on IS NOT NULL AND verified_by != ''))
        );
        CREATE INDEX idx_actions_hazard ON corrective_actions (hazard_id, status);
        CREATE INDEX idx_actions_due ON corrective_actions (status, due_on);
        CREATE INDEX idx_actions_assignee
            ON corrective_actions (assignee_person_id, status);

        CREATE TABLE safety_inspections (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            stage_id INTEGER REFERENCES stages (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('fire_alarm', 'emergency_lighting', 'rigging',
                                'electrical', 'seating', 'other')),
            performed_on TEXT NOT NULL,
            next_due_on TEXT NOT NULL,
            result TEXT NOT NULL
                CHECK (result IN ('pass', 'pass_with_actions', 'fail')),
            inspector_name TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (next_due_on > performed_on),
            CHECK (result != 'fail' OR note != '')
        );
        CREATE INDEX idx_inspections_venue
            ON safety_inspections (venue_id, kind, performed_on);
        CREATE INDEX idx_inspections_due
            ON safety_inspections (next_due_on);
        """,
    ),
    (
        16,
        """
        CREATE TABLE access_provisions (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('captioned', 'audio_described',
                                'sign_language', 'relaxed', 'touch_tour',
                                'large_print', 'hearing_loop')),
            provider_name TEXT NOT NULL DEFAULT '',
            equipment_note TEXT NOT NULL DEFAULT '',
            capacity INTEGER NOT NULL CHECK (capacity >= 1),
            booking_deadline TEXT,
            start_offset_minutes INTEGER
                CHECK (start_offset_minutes IS NULL
                       OR start_offset_minutes >= 0),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'confirmed', 'delivered',
                                  'cancelled')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (kind != 'touch_tour'
                   OR (start_offset_minutes IS NOT NULL
                       AND start_offset_minutes > 0))
        );
        CREATE UNIQUE INDEX idx_access_provision_live_kind
            ON access_provisions (performance_id, kind)
            WHERE status != 'cancelled';
        CREATE INDEX idx_access_provisions_performance
            ON access_provisions (performance_id, status);

        CREATE TABLE access_requests (
            id INTEGER PRIMARY KEY,
            provision_id INTEGER NOT NULL REFERENCES access_provisions (id),
            patron_name TEXT NOT NULL,
            patron_email TEXT NOT NULL DEFAULT '',
            party_size INTEGER NOT NULL DEFAULT 1 CHECK (party_size >= 1),
            seats_requested INTEGER NOT NULL DEFAULT 1
                CHECK (seats_requested >= 1),
            status TEXT NOT NULL DEFAULT 'requested'
                CHECK (status IN ('requested', 'approved', 'waitlisted',
                                  'fulfilled', 'declined', 'cancelled')),
            decline_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (status != 'declined' OR decline_reason != '')
        );
        CREATE INDEX idx_access_requests_provision
            ON access_requests (provision_id, status, id);

        CREATE TABLE access_equipment_pools (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('headset', 'receiver', 'caption_unit',
                                'hearing_loop_unit', 'other')),
            total_count INTEGER NOT NULL CHECK (total_count >= 0),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (venue_id, kind)
        );

        CREATE TABLE access_equipment_allocations (
            id INTEGER PRIMARY KEY,
            provision_id INTEGER NOT NULL REFERENCES access_provisions (id),
            pool_id INTEGER NOT NULL REFERENCES access_equipment_pools (id),
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            status TEXT NOT NULL DEFAULT 'allocated'
                CHECK (status IN ('allocated', 'released')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE UNIQUE INDEX idx_access_allocation_live
            ON access_equipment_allocations (provision_id, pool_id)
            WHERE status = 'allocated';
        CREATE INDEX idx_access_allocations_pool
            ON access_equipment_allocations (pool_id, status);
        """,
    ),
    (
        17,
        """
        CREATE TABLE education_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('workshop', 'masterclass', 'school_visit',
                                'backstage_tour', 'talk')),
            production_id INTEGER REFERENCES productions (id),
            age_min INTEGER CHECK (age_min IS NULL OR age_min >= 0),
            age_max INTEGER CHECK (age_max IS NULL OR age_max >= 0),
            capacity INTEGER NOT NULL CHECK (capacity >= 1),
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'open', 'closed', 'cancelled',
                                  'completed')),
            description TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (age_max IS NULL OR age_min IS NULL OR age_max >= age_min)
        );
        CREATE INDEX idx_education_programmes_status
            ON education_programmes (status, kind);
        CREATE INDEX idx_education_programmes_production
            ON education_programmes (production_id, status);

        CREATE TABLE education_sessions (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES education_programmes (id),
            room_id INTEGER REFERENCES rehearsal_rooms (id),
            venue_name TEXT NOT NULL DEFAULT '',
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            facilitator_person_id INTEGER NOT NULL REFERENCES people (id),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'cancelled')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (ends_at > starts_at),
            CHECK (room_id IS NOT NULL OR venue_name != '')
        );
        CREATE INDEX idx_education_sessions_programme
            ON education_sessions (programme_id, starts_at, status);
        CREATE INDEX idx_education_sessions_facilitator
            ON education_sessions (facilitator_person_id, starts_at, status);
        CREATE INDEX idx_education_sessions_room
            ON education_sessions (room_id, starts_at, status);

        CREATE TABLE education_enrolments (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES education_programmes (id),
            participant_name TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            seats INTEGER NOT NULL DEFAULT 1 CHECK (seats >= 1),
            concession_bp INTEGER NOT NULL DEFAULT 0
                CHECK (concession_bp BETWEEN 0 AND 10000),
            amount_due_cents INTEGER NOT NULL CHECK (amount_due_cents >= 0),
            amount_paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (amount_paid_cents >= 0),
            payment_status TEXT NOT NULL DEFAULT 'unpaid'
                CHECK (payment_status IN ('unpaid', 'part_paid', 'paid',
                                          'waived')),
            waive_reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'enrolled'
                CHECK (status IN ('enrolled', 'waitlisted', 'cancelled',
                                  'attended', 'no_show')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (amount_paid_cents <= amount_due_cents
                   OR payment_status = 'waived'),
            CHECK (payment_status != 'waived' OR waive_reason != '')
        );
        CREATE INDEX idx_education_enrolments_programme
            ON education_enrolments (programme_id, status, id);

        CREATE TABLE education_payments (
            id INTEGER PRIMARY KEY,
            enrolment_id INTEGER NOT NULL REFERENCES education_enrolments (id),
            paid_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            method TEXT NOT NULL DEFAULT 'card'
                CHECK (method IN ('card', 'transfer', 'cheque', 'cash')),
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_education_payments_enrolment
            ON education_payments (enrolment_id, paid_on);
        """,
    ),
    (
        18,
        """
        CREATE TABLE hire_clients (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'company'
                CHECK (kind IN ('company', 'individual', 'charity',
                                'public', 'other')),
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            discount_bp INTEGER NOT NULL DEFAULT 0
                CHECK (discount_bp BETWEEN 0 AND 10000),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );

        CREATE TABLE hire_spaces (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            stage_id INTEGER REFERENCES stages (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('stage', 'foyer', 'studio', 'bar',
                                'meeting', 'other')),
            capacity INTEGER NOT NULL DEFAULT 0 CHECK (capacity >= 0),
            hourly_rate_cents INTEGER NOT NULL DEFAULT 0
                CHECK (hourly_rate_cents >= 0),
            day_rate_cents INTEGER NOT NULL DEFAULT 0
                CHECK (day_rate_cents >= 0),
            min_hours INTEGER NOT NULL DEFAULT 1 CHECK (min_hours >= 1),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            UNIQUE (venue_id, code),
            CHECK (hourly_rate_cents > 0 OR day_rate_cents > 0)
        );
        CREATE INDEX idx_hire_spaces_venue ON hire_spaces (venue_id, status);

        CREATE TABLE hire_bookings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            space_id INTEGER NOT NULL REFERENCES hire_spaces (id),
            client_id INTEGER NOT NULL REFERENCES hire_clients (id),
            title TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            attendees INTEGER NOT NULL DEFAULT 0 CHECK (attendees >= 0),
            rate_basis TEXT NOT NULL DEFAULT 'hourly'
                CHECK (rate_basis IN ('hourly', 'day')),
            billable_units INTEGER NOT NULL CHECK (billable_units >= 1),
            gross_cents INTEGER NOT NULL CHECK (gross_cents >= 0),
            discount_cents INTEGER NOT NULL DEFAULT 0
                CHECK (discount_cents >= 0),
            total_cents INTEGER NOT NULL DEFAULT 0 CHECK (total_cents >= 0),
            deposit_bp INTEGER NOT NULL DEFAULT 2500
                CHECK (deposit_bp BETWEEN 0 AND 10000),
            deposit_due_cents INTEGER NOT NULL DEFAULT 0
                CHECK (deposit_due_cents >= 0),
            status TEXT NOT NULL DEFAULT 'enquiry'
                CHECK (status IN ('enquiry', 'provisional', 'confirmed',
                                  'completed', 'cancelled')),
            cancellation_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cancellation_fee_cents >= 0),
            refund_due_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_due_cents >= 0),
            cancellation_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (ends_at > starts_at),
            CHECK (discount_cents <= gross_cents)
        );
        CREATE INDEX idx_hire_bookings_space
            ON hire_bookings (space_id, status, starts_at);
        CREATE INDEX idx_hire_bookings_client
            ON hire_bookings (client_id, starts_at);
        CREATE INDEX idx_hire_bookings_status
            ON hire_bookings (status, starts_at);

        CREATE TABLE hire_extras (
            id INTEGER PRIMARY KEY,
            booking_id INTEGER NOT NULL REFERENCES hire_bookings (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('staffing', 'equipment', 'catering',
                                'cleaning', 'security', 'other')),
            description TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
            unit_cents INTEGER NOT NULL CHECK (unit_cents >= 0)
        );
        CREATE INDEX idx_hire_extras_booking ON hire_extras (booking_id);

        CREATE TABLE hire_payments (
            id INTEGER PRIMARY KEY,
            booking_id INTEGER NOT NULL REFERENCES hire_bookings (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('deposit', 'balance', 'refund')),
            paid_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            method TEXT NOT NULL DEFAULT 'card'
                CHECK (method IN ('card', 'transfer', 'cheque', 'cash')),
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_hire_payments_booking
            ON hire_payments (booking_id, paid_on);
        """,
    ),
    (
        19,
        """
        CREATE TABLE donors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'individual'
                CHECK (kind IN ('individual', 'household', 'company',
                                'trust', 'foundation')),
            email TEXT NOT NULL DEFAULT '',
            anonymous_default INTEGER NOT NULL DEFAULT 0
                CHECK (anonymous_default IN (0, 1)),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );

        CREATE TABLE giving_campaigns (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            production_id INTEGER REFERENCES productions (id),
            target_cents INTEGER NOT NULL CHECK (target_cents > 0),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'open', 'closed', 'cancelled')),
            description TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (ends_on >= starts_on)
        );
        CREATE INDEX idx_campaigns_status
            ON giving_campaigns (status, starts_on);

        CREATE TABLE donations (
            id INTEGER PRIMARY KEY,
            donor_id INTEGER NOT NULL REFERENCES donors (id),
            campaign_id INTEGER REFERENCES giving_campaigns (id),
            production_id INTEGER REFERENCES productions (id),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            given_on TEXT NOT NULL,
            method TEXT NOT NULL DEFAULT 'card'
                CHECK (method IN ('card', 'transfer', 'cheque', 'cash',
                                  'direct_debit')),
            gift_aid INTEGER NOT NULL DEFAULT 0 CHECK (gift_aid IN (0, 1)),
            reclaim_bp INTEGER NOT NULL DEFAULT 2500
                CHECK (reclaim_bp BETWEEN 0 AND 10000),
            anonymous INTEGER NOT NULL DEFAULT 0
                CHECK (anonymous IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'received'
                CHECK (status IN ('received', 'refunded')),
            refund_reason TEXT NOT NULL DEFAULT '',
            reference TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (status != 'refunded' OR refund_reason != '')
        );
        CREATE INDEX idx_donations_donor ON donations (donor_id, given_on);
        CREATE INDEX idx_donations_campaign
            ON donations (campaign_id, status, given_on);

        CREATE TABLE pledges (
            id INTEGER PRIMARY KEY,
            donor_id INTEGER NOT NULL REFERENCES donors (id),
            campaign_id INTEGER REFERENCES giving_campaigns (id),
            total_cents INTEGER NOT NULL CHECK (total_cents > 0),
            instalments INTEGER NOT NULL CHECK (instalments >= 1),
            frequency TEXT NOT NULL DEFAULT 'monthly'
                CHECK (frequency IN ('monthly', 'quarterly', 'annual')),
            starts_on TEXT NOT NULL,
            gift_aid INTEGER NOT NULL DEFAULT 0 CHECK (gift_aid IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'fulfilled', 'cancelled')),
            cancel_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (status != 'cancelled' OR cancel_reason != '')
        );
        CREATE INDEX idx_pledges_donor ON pledges (donor_id, status);
        CREATE INDEX idx_pledges_campaign ON pledges (campaign_id, status);

        CREATE TABLE pledge_payments (
            id INTEGER PRIMARY KEY,
            pledge_id INTEGER NOT NULL REFERENCES pledges (id),
            paid_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            method TEXT NOT NULL DEFAULT 'direct_debit'
                CHECK (method IN ('card', 'transfer', 'cheque', 'cash',
                                  'direct_debit')),
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_pledge_payments_pledge
            ON pledge_payments (pledge_id, paid_on);

        CREATE TABLE sponsorships (
            id INTEGER PRIMARY KEY,
            donor_id INTEGER NOT NULL REFERENCES donors (id),
            production_id INTEGER NOT NULL REFERENCES productions (id),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            benefits TEXT NOT NULL DEFAULT '',
            starts_on TEXT,
            ends_on TEXT,
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'agreed', 'active',
                                  'fulfilled', 'cancelled')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (ends_on IS NULL OR starts_on IS NULL OR ends_on >= starts_on)
        );
        CREATE INDEX idx_sponsorships_production
            ON sponsorships (production_id, status);
        CREATE INDEX idx_sponsorships_donor ON sponsorships (donor_id, status);

        CREATE TABLE sponsorship_payments (
            id INTEGER PRIMARY KEY,
            sponsorship_id INTEGER NOT NULL REFERENCES sponsorships (id),
            paid_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            method TEXT NOT NULL DEFAULT 'transfer'
                CHECK (method IN ('card', 'transfer', 'cheque', 'cash',
                                  'direct_debit')),
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_sponsorship_payments
            ON sponsorship_payments (sponsorship_id, paid_on);
        """,
    ),
    (
        20,
        """
        CREATE TABLE marketing_campaigns (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            production_id INTEGER REFERENCES productions (id),
            budget_cents INTEGER NOT NULL DEFAULT 0 CHECK (budget_cents >= 0),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'active', 'completed',
                                  'cancelled')),
            objective TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (ends_on >= starts_on)
        );
        CREATE INDEX idx_marketing_campaigns_status
            ON marketing_campaigns (status, starts_on);

        CREATE TABLE marketing_spend (
            id INTEGER PRIMARY KEY,
            campaign_id INTEGER NOT NULL REFERENCES marketing_campaigns (id),
            channel TEXT NOT NULL
                CHECK (channel IN ('print', 'outdoor', 'social', 'email',
                                   'radio', 'tv', 'partnership', 'other')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            spent_on TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            supplier TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_marketing_spend_campaign
            ON marketing_spend (campaign_id, spent_on);
        CREATE INDEX idx_marketing_spend_channel
            ON marketing_spend (channel, spent_on);

        CREATE TABLE promo_codes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            campaign_id INTEGER REFERENCES marketing_campaigns (id),
            production_id INTEGER REFERENCES productions (id),
            discount_kind TEXT NOT NULL
                CHECK (discount_kind IN ('percent', 'fixed')),
            discount_bp INTEGER NOT NULL DEFAULT 0
                CHECK (discount_bp BETWEEN 0 AND 10000),
            discount_cents INTEGER NOT NULL DEFAULT 0
                CHECK (discount_cents >= 0),
            cap_cents INTEGER CHECK (cap_cents IS NULL OR cap_cents > 0),
            valid_from TEXT,
            valid_until TEXT,
            max_redemptions INTEGER
                CHECK (max_redemptions IS NULL OR max_redemptions >= 1),
            min_basket_cents INTEGER NOT NULL DEFAULT 0
                CHECK (min_basket_cents >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (valid_until IS NULL OR valid_from IS NULL
                   OR valid_until >= valid_from),
            CHECK ((discount_kind = 'percent' AND discount_bp > 0)
                   OR (discount_kind = 'fixed' AND discount_cents > 0))
        );
        CREATE INDEX idx_promo_codes_campaign
            ON promo_codes (campaign_id, status);

        CREATE TABLE promo_redemptions (
            id INTEGER PRIMARY KEY,
            promo_code_id INTEGER NOT NULL REFERENCES promo_codes (id),
            redeemed_on TEXT NOT NULL,
            basket_cents INTEGER NOT NULL CHECK (basket_cents > 0),
            discount_cents INTEGER NOT NULL CHECK (discount_cents >= 0),
            order_reference TEXT NOT NULL DEFAULT '',
            CHECK (discount_cents <= basket_cents)
        );
        CREATE INDEX idx_promo_redemptions_code
            ON promo_redemptions (promo_code_id, redeemed_on);

        CREATE TABLE press_reviews (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            outlet TEXT NOT NULL,
            critic TEXT NOT NULL DEFAULT '',
            stars_x2 INTEGER NOT NULL CHECK (stars_x2 BETWEEN 0 AND 10),
            published_on TEXT NOT NULL,
            quote TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_press_reviews_production
            ON press_reviews (production_id, stars_x2);
        """,
    ),
    (
        21,
        """
        CREATE TABLE audition_sessions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            role_id INTEGER REFERENCES roles (id),
            kind TEXT NOT NULL DEFAULT 'initial'
                CHECK (kind IN ('initial', 'callback')),
            title TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'open', 'closed', 'completed',
                                  'cancelled')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (ends_at > starts_at)
        );
        CREATE INDEX idx_audition_sessions_production
            ON audition_sessions (production_id, starts_at);
        CREATE INDEX idx_audition_sessions_status
            ON audition_sessions (status, starts_at);

        CREATE TABLE audition_slots (
            id INTEGER PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES audition_sessions (id),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            room TEXT NOT NULL DEFAULT '',
            capacity INTEGER NOT NULL DEFAULT 1 CHECK (capacity >= 1),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed', 'cancelled')),
            CHECK (ends_at > starts_at)
        );
        CREATE INDEX idx_audition_slots_session
            ON audition_slots (session_id, starts_at);

        CREATE TABLE audition_applications (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            role_id INTEGER REFERENCES roles (id),
            person_id INTEGER REFERENCES people (id),
            applicant_name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT NOT NULL DEFAULT '',
            agent_name TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL DEFAULT 'initial'
                CHECK (stage IN ('initial', 'callback')),
            status TEXT NOT NULL DEFAULT 'applied'
                CHECK (status IN ('applied', 'booked', 'seen', 'callback',
                                  'offered', 'waitlisted', 'rejected',
                                  'withdrawn')),
            decision_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_audition_applications_production
            ON audition_applications (production_id, status);
        CREATE INDEX idx_audition_applications_email
            ON audition_applications (production_id, email);

        CREATE TABLE audition_bookings (
            id INTEGER PRIMARY KEY,
            application_id INTEGER NOT NULL
                REFERENCES audition_applications (id),
            slot_id INTEGER NOT NULL REFERENCES audition_slots (id),
            status TEXT NOT NULL DEFAULT 'booked'
                CHECK (status IN ('booked', 'checked_in', 'no_show',
                                  'cancelled')),
            checked_in_at TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_audition_bookings_slot
            ON audition_bookings (slot_id, status);
        CREATE INDEX idx_audition_bookings_application
            ON audition_bookings (application_id, status);

        CREATE TABLE audition_scores (
            id INTEGER PRIMARY KEY,
            application_id INTEGER NOT NULL
                REFERENCES audition_applications (id),
            session_id INTEGER NOT NULL REFERENCES audition_sessions (id),
            panellist TEXT NOT NULL,
            criterion TEXT NOT NULL
                CHECK (criterion IN ('acting', 'singing', 'dancing',
                                     'presence', 'suitability')),
            score_x2 INTEGER NOT NULL CHECK (score_x2 BETWEEN 0 AND 20),
            comment TEXT NOT NULL DEFAULT '',
            UNIQUE (application_id, session_id, panellist, criterion)
        );
        CREATE INDEX idx_audition_scores_application
            ON audition_scores (application_id, session_id);
        """,
    ),
    (
        22,
        """
        CREATE TABLE pay_rates (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL REFERENCES people (id),
            production_id INTEGER REFERENCES productions (id),
            kind TEXT NOT NULL CHECK (kind IN ('hourly', 'weekly')),
            rate_cents INTEGER NOT NULL CHECK (rate_cents > 0),
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            overtime_bp INTEGER NOT NULL DEFAULT 15000
                CHECK (overtime_bp BETWEEN 10000 AND 40000),
            min_call_minutes INTEGER NOT NULL DEFAULT 180
                CHECK (min_call_minutes BETWEEN 0 AND 720),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (effective_to IS NULL OR effective_to >= effective_from)
        );
        CREATE INDEX idx_pay_rates_person
            ON pay_rates (person_id, effective_from);

        CREATE TABLE pay_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved', 'paid', 'cancelled')),
            tax_bp INTEGER NOT NULL DEFAULT 0 CHECK (tax_bp BETWEEN 0 AND 10000),
            pension_bp INTEGER NOT NULL DEFAULT 0
                CHECK (pension_bp BETWEEN 0 AND 10000),
            union_bp INTEGER NOT NULL DEFAULT 0
                CHECK (union_bp BETWEEN 0 AND 10000),
            pay_date TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (period_end >= period_start),
            CHECK (tax_bp + pension_bp + union_bp <= 10000)
        );
        CREATE INDEX idx_pay_runs_period ON pay_runs (period_start, status);

        CREATE TABLE timesheet_entries (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL REFERENCES people (id),
            production_id INTEGER REFERENCES productions (id),
            contract_id INTEGER REFERENCES contracts (id),
            performance_id INTEGER REFERENCES performances (id),
            work_date TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('rehearsal', 'performance', 'tech', 'office',
                                'travel')),
            minutes INTEGER NOT NULL CHECK (minutes BETWEEN 1 AND 960),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'submitted', 'approved',
                                  'rejected')),
            pay_run_id INTEGER REFERENCES pay_runs (id),
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_timesheets_person
            ON timesheet_entries (person_id, work_date);
        CREATE INDEX idx_timesheets_run
            ON timesheet_entries (pay_run_id, status);
        CREATE INDEX idx_timesheets_date
            ON timesheet_entries (work_date, status);

        CREATE TABLE pay_run_lines (
            id INTEGER PRIMARY KEY,
            pay_run_id INTEGER NOT NULL REFERENCES pay_runs (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            production_id INTEGER REFERENCES productions (id),
            rate_kind TEXT NOT NULL CHECK (rate_kind IN ('hourly', 'weekly')),
            entries INTEGER NOT NULL DEFAULT 0 CHECK (entries >= 0),
            straight_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (straight_minutes >= 0),
            overtime_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (overtime_minutes >= 0),
            billed_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (billed_minutes >= 0),
            gross_cents INTEGER NOT NULL DEFAULT 0 CHECK (gross_cents >= 0),
            UNIQUE (pay_run_id, person_id, production_id, rate_kind)
        );
        CREATE INDEX idx_pay_run_lines_run
            ON pay_run_lines (pay_run_id, person_id);
        """,
    ),
    (
        23,
        """
        CREATE TABLE concession_products (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('bar', 'snack', 'merch', 'programme',
                                    'other')),
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
            perishable INTEGER NOT NULL DEFAULT 0 CHECK (perishable IN (0, 1)),
            reorder_level INTEGER NOT NULL DEFAULT 0 CHECK (reorder_level >= 0),
            unit TEXT NOT NULL DEFAULT 'each',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_concession_products_category
            ON concession_products (category, status);

        CREATE TABLE concession_batches (
            id INTEGER PRIMARY KEY,
            product_id INTEGER NOT NULL REFERENCES concession_products (id),
            batch_code TEXT NOT NULL,
            quantity_received INTEGER NOT NULL CHECK (quantity_received > 0),
            quantity_remaining INTEGER NOT NULL CHECK (quantity_remaining >= 0),
            unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents >= 0),
            received_on TEXT NOT NULL,
            expires_on TEXT,
            supplier TEXT NOT NULL DEFAULT '',
            UNIQUE (product_id, batch_code),
            CHECK (quantity_remaining <= quantity_received),
            CHECK (expires_on IS NULL OR expires_on >= received_on)
        );
        CREATE INDEX idx_concession_batches_product
            ON concession_batches (product_id, expires_on);

        CREATE TABLE concession_sales (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER REFERENCES performances (id),
            sold_on TEXT NOT NULL,
            payment_method TEXT NOT NULL DEFAULT 'card'
                CHECK (payment_method IN ('cash', 'card', 'contactless',
                                          'comp')),
            status TEXT NOT NULL DEFAULT 'completed'
                CHECK (status IN ('completed', 'refunded')),
            subtotal_cents INTEGER NOT NULL DEFAULT 0 CHECK (subtotal_cents >= 0),
            discount_bp INTEGER NOT NULL DEFAULT 0
                CHECK (discount_bp BETWEEN 0 AND 10000),
            discount_cents INTEGER NOT NULL DEFAULT 0
                CHECK (discount_cents >= 0),
            total_cents INTEGER NOT NULL DEFAULT 0 CHECK (total_cents >= 0),
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            refunded_on TEXT,
            refund_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (discount_cents <= subtotal_cents)
        );
        CREATE INDEX idx_concession_sales_performance
            ON concession_sales (performance_id, status);
        CREATE INDEX idx_concession_sales_date
            ON concession_sales (sold_on, status);

        CREATE TABLE concession_sale_lines (
            id INTEGER PRIMARY KEY,
            sale_id INTEGER NOT NULL REFERENCES concession_sales (id),
            product_id INTEGER NOT NULL REFERENCES concession_products (id),
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
            line_total_cents INTEGER NOT NULL CHECK (line_total_cents >= 0)
        );
        CREATE INDEX idx_concession_sale_lines_sale
            ON concession_sale_lines (sale_id);
        CREATE INDEX idx_concession_sale_lines_product
            ON concession_sale_lines (product_id);

        CREATE TABLE concession_allocations (
            id INTEGER PRIMARY KEY,
            sale_line_id INTEGER NOT NULL
                REFERENCES concession_sale_lines (id),
            batch_id INTEGER NOT NULL REFERENCES concession_batches (id),
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents >= 0)
        );
        CREATE INDEX idx_concession_allocations_line
            ON concession_allocations (sale_line_id);
        CREATE INDEX idx_concession_allocations_batch
            ON concession_allocations (batch_id);

        CREATE TABLE concession_wastage (
            id INTEGER PRIMARY KEY,
            product_id INTEGER NOT NULL REFERENCES concession_products (id),
            batch_id INTEGER REFERENCES concession_batches (id),
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            reason TEXT NOT NULL
                CHECK (reason IN ('spoilage', 'breakage', 'expiry', 'theft',
                                  'other')),
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            recorded_on TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_concession_wastage_product
            ON concession_wastage (product_id, recorded_on);
        """,
    ),
    (
        24,
        """
        CREATE TABLE voucher_designs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            face_value_cents INTEGER NOT NULL DEFAULT 0
                CHECK (face_value_cents >= 0),
            min_value_cents INTEGER NOT NULL DEFAULT 0
                CHECK (min_value_cents >= 0),
            max_value_cents INTEGER NOT NULL DEFAULT 0
                CHECK (max_value_cents >= 0),
            validity_days INTEGER NOT NULL DEFAULT 365
                CHECK (validity_days > 0),
            allow_partial INTEGER NOT NULL DEFAULT 1
                CHECK (allow_partial IN (0, 1)),
            transferable INTEGER NOT NULL DEFAULT 1
                CHECK (transferable IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            CHECK (max_value_cents = 0 OR max_value_cents >= min_value_cents)
        );

        CREATE TABLE vouchers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            design_id INTEGER NOT NULL REFERENCES voucher_designs (id),
            face_value_cents INTEGER NOT NULL CHECK (face_value_cents > 0),
            loaded_cents INTEGER NOT NULL CHECK (loaded_cents > 0),
            balance_cents INTEGER NOT NULL CHECK (balance_cents >= 0),
            paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
            refunded_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refunded_cents >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'redeemed', 'expired',
                                  'void', 'refunded')),
            channel TEXT NOT NULL DEFAULT 'box_office'
                CHECK (channel IN ('box_office', 'online', 'phone',
                                   'comp')),
            issued_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            purchaser_name TEXT NOT NULL DEFAULT '',
            purchaser_email TEXT NOT NULL DEFAULT '',
            recipient_name TEXT NOT NULL DEFAULT '',
            recipient_email TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            transfers INTEGER NOT NULL DEFAULT 0 CHECK (transfers >= 0),
            closed_on TEXT,
            close_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
                DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (expires_on >= issued_on),
            CHECK (balance_cents <= loaded_cents)
        );
        CREATE INDEX idx_vouchers_status_expiry
            ON vouchers (status, expires_on);
        CREATE INDEX idx_vouchers_design ON vouchers (design_id, status);
        CREATE INDEX idx_vouchers_issued ON vouchers (issued_on);

        CREATE TABLE voucher_redemptions (
            id INTEGER PRIMARY KEY,
            voucher_id INTEGER NOT NULL REFERENCES vouchers (id),
            redeemed_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            purpose TEXT NOT NULL DEFAULT 'tickets'
                CHECK (purpose IN ('tickets', 'concessions', 'education',
                                   'hire', 'other')),
            order_id INTEGER REFERENCES orders (id),
            performance_id INTEGER REFERENCES performances (id),
            status TEXT NOT NULL DEFAULT 'completed'
                CHECK (status IN ('completed', 'reversed')),
            reversed_on TEXT,
            reverse_reason TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_voucher_redemptions_voucher
            ON voucher_redemptions (voucher_id, status);
        CREATE INDEX idx_voucher_redemptions_date
            ON voucher_redemptions (redeemed_on, status);

        CREATE TABLE voucher_topups (
            id INTEGER PRIMARY KEY,
            voucher_id INTEGER NOT NULL REFERENCES vouchers (id),
            topped_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            paid_cents INTEGER NOT NULL CHECK (paid_cents >= 0),
            payment_method TEXT NOT NULL DEFAULT 'card'
                CHECK (payment_method IN ('cash', 'card', 'contactless',
                                          'comp')),
            previous_expires_on TEXT NOT NULL,
            new_expires_on TEXT NOT NULL
        );
        CREATE INDEX idx_voucher_topups_voucher
            ON voucher_topups (voucher_id, topped_on);
        """,
    ),
    (
        25,
        """
        CREATE TABLE orchestra_chairs (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            instrument TEXT NOT NULL,
            chair_no INTEGER NOT NULL CHECK (chair_no > 0),
            is_principal INTEGER NOT NULL DEFAULT 0
                CHECK (is_principal IN (0, 1)),
            doubling TEXT NOT NULL DEFAULT '',
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            rehearsal_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (rehearsal_fee_cents >= 0),
            doubling_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (doubling_fee_cents >= 0),
            cartage_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cartage_cents >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'cut')),
            UNIQUE (production_id, instrument, chair_no)
        );
        CREATE INDEX idx_orchestra_chairs_production
            ON orchestra_chairs (production_id, instrument, chair_no);

        CREATE TABLE orchestra_assignments (
            id INTEGER PRIMARY KEY,
            chair_id INTEGER NOT NULL REFERENCES orchestra_chairs (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            kind TEXT NOT NULL DEFAULT 'regular'
                CHECK (kind IN ('regular', 'deputy')),
            starts_on TEXT NOT NULL,
            ends_on TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'ended')),
            CHECK (ends_on IS NULL OR ends_on >= starts_on)
        );
        CREATE INDEX idx_orchestra_assignments_chair
            ON orchestra_assignments (chair_id, status, starts_on);
        CREATE INDEX idx_orchestra_assignments_person
            ON orchestra_assignments (person_id, status);

        CREATE TABLE orchestra_rosters (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL UNIQUE
                REFERENCES performances (id),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'confirmed', 'paid')),
            created_at TEXT NOT NULL
                DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            confirmed_at TEXT,
            paid_at TEXT
        );

        CREATE TABLE orchestra_roster_lines (
            id INTEGER PRIMARY KEY,
            roster_id INTEGER NOT NULL REFERENCES orchestra_rosters (id),
            chair_id INTEGER NOT NULL REFERENCES orchestra_chairs (id),
            person_id INTEGER REFERENCES people (id),
            kind TEXT NOT NULL DEFAULT 'regular'
                CHECK (kind IN ('regular', 'deputy', 'vacant')),
            base_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (base_fee_cents >= 0),
            doubling_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (doubling_fee_cents >= 0),
            cartage_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cartage_cents >= 0),
            deputy_premium_cents INTEGER NOT NULL DEFAULT 0
                CHECK (deputy_premium_cents >= 0),
            total_cents INTEGER NOT NULL DEFAULT 0 CHECK (total_cents >= 0),
            UNIQUE (roster_id, chair_id)
        );
        CREATE INDEX idx_orchestra_lines_roster
            ON orchestra_roster_lines (roster_id);
        CREATE INDEX idx_orchestra_lines_person
            ON orchestra_roster_lines (person_id);

        CREATE TABLE music_parts (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            title TEXT NOT NULL,
            instrument TEXT NOT NULL DEFAULT '',
            copies INTEGER NOT NULL DEFAULT 1 CHECK (copies > 0),
            hire_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (hire_fee_cents >= 0),
            replacement_cents INTEGER NOT NULL DEFAULT 0
                CHECK (replacement_cents >= 0),
            status TEXT NOT NULL DEFAULT 'held'
                CHECK (status IN ('held', 'returned')),
            UNIQUE (production_id, code)
        );
        CREATE INDEX idx_music_parts_production
            ON music_parts (production_id, status);

        CREATE TABLE music_part_issues (
            id INTEGER PRIMARY KEY,
            part_id INTEGER NOT NULL REFERENCES music_parts (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            issued_on TEXT NOT NULL,
            due_on TEXT,
            returned_on TEXT,
            status TEXT NOT NULL DEFAULT 'out'
                CHECK (status IN ('out', 'returned', 'lost')),
            charge_cents INTEGER NOT NULL DEFAULT 0
                CHECK (charge_cents >= 0),
            CHECK (due_on IS NULL OR due_on >= issued_on),
            CHECK (returned_on IS NULL OR returned_on >= issued_on)
        );
        CREATE INDEX idx_music_part_issues_part
            ON music_part_issues (part_id, status);
        CREATE INDEX idx_music_part_issues_person
            ON music_part_issues (person_id, status);
        """,
    ),
    (
        26,
        """
        CREATE TABLE maintenance_assets (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('hvac', 'electrical', 'plumbing',
                                    'rigging', 'fire', 'lift',
                                    'stage_machinery', 'other')),
            location TEXT NOT NULL DEFAULT '',
            installed_on TEXT,
            service_interval_days INTEGER NOT NULL DEFAULT 365
                CHECK (service_interval_days > 0),
            last_serviced_on TEXT,
            next_due_on TEXT,
            criticality TEXT NOT NULL DEFAULT 'normal'
                CHECK (criticality IN ('low', 'normal', 'high',
                                       'safety')),
            replacement_cents INTEGER NOT NULL DEFAULT 0
                CHECK (replacement_cents >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            UNIQUE (venue_id, code)
        );
        CREATE INDEX idx_maintenance_assets_venue
            ON maintenance_assets (venue_id, status, next_due_on);

        CREATE TABLE maintenance_contracts (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            contractor TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('hvac', 'electrical', 'plumbing',
                                    'rigging', 'fire', 'lift',
                                    'stage_machinery', 'other')),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            annual_cents INTEGER NOT NULL DEFAULT 0
                CHECK (annual_cents >= 0),
            visits_included INTEGER NOT NULL DEFAULT 0
                CHECK (visits_included >= 0),
            response_hours INTEGER NOT NULL DEFAULT 0
                CHECK (response_hours >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'ended')),
            UNIQUE (venue_id, code),
            CHECK (ends_on >= starts_on)
        );
        CREATE INDEX idx_maintenance_contracts_venue
            ON maintenance_contracts (venue_id, category, status);

        CREATE TABLE work_orders (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            asset_id INTEGER REFERENCES maintenance_assets (id),
            title TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'reactive'
                CHECK (kind IN ('planned', 'reactive', 'inspection')),
            priority TEXT NOT NULL DEFAULT 'normal'
                CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'scheduled', 'in_progress',
                                  'on_hold', 'completed', 'cancelled')),
            reported_on TEXT NOT NULL,
            scheduled_on TEXT,
            completed_on TEXT,
            contractor TEXT NOT NULL DEFAULT '',
            estimated_cents INTEGER NOT NULL DEFAULT 0
                CHECK (estimated_cents >= 0),
            actual_cents INTEGER NOT NULL DEFAULT 0
                CHECK (actual_cents >= 0),
            downtime_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (downtime_minutes >= 0),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (scheduled_on IS NULL OR scheduled_on >= reported_on),
            CHECK (completed_on IS NULL OR completed_on >= reported_on)
        );
        CREATE INDEX idx_work_orders_venue
            ON work_orders (venue_id, status, priority);
        CREATE INDEX idx_work_orders_asset ON work_orders (asset_id, status);

        CREATE TABLE service_records (
            id INTEGER PRIMARY KEY,
            asset_id INTEGER NOT NULL REFERENCES maintenance_assets (id),
            work_order_id INTEGER REFERENCES work_orders (id),
            contract_id INTEGER REFERENCES maintenance_contracts (id),
            serviced_on TEXT NOT NULL,
            contractor TEXT NOT NULL DEFAULT '',
            result TEXT NOT NULL DEFAULT 'pass'
                CHECK (result IN ('pass', 'fail', 'advisory')),
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            covered_by_contract INTEGER NOT NULL DEFAULT 0
                CHECK (covered_by_contract IN (0, 1)),
            certificate_ref TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_service_records_asset
            ON service_records (asset_id, serviced_on);
        CREATE INDEX idx_service_records_contract
            ON service_records (contract_id, serviced_on);
        """,
    ),
    (
        27,
        """
        CREATE TABLE young_performers (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL UNIQUE REFERENCES people (id),
            date_of_birth TEXT NOT NULL,
            guardian_name TEXT NOT NULL,
            guardian_contact TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            medical_notes TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE performance_licences (
            id INTEGER PRIMARY KEY,
            young_id INTEGER NOT NULL REFERENCES young_performers (id),
            production_id INTEGER NOT NULL REFERENCES productions (id),
            authority TEXT NOT NULL,
            licence_ref TEXT NOT NULL DEFAULT '',
            valid_from TEXT NOT NULL,
            valid_to TEXT NOT NULL,
            max_performances INTEGER NOT NULL CHECK (max_performances > 0),
            max_hours_per_week INTEGER NOT NULL DEFAULT 12
                CHECK (max_hours_per_week > 0),
            conditions TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'applied'
                CHECK (status IN ('applied', 'granted', 'refused',
                                  'revoked', 'expired')),
            CHECK (valid_to >= valid_from)
        );
        CREATE INDEX idx_performance_licences_young
            ON performance_licences (young_id, status);
        CREATE INDEX idx_performance_licences_production
            ON performance_licences (production_id, status);

        CREATE TABLE chaperones (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL UNIQUE REFERENCES people (id),
            licence_ref TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_to TEXT NOT NULL,
            max_children INTEGER NOT NULL DEFAULT 12
                CHECK (max_children > 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'retired')),
            CHECK (valid_to >= valid_from)
        );

        CREATE TABLE young_calls (
            id INTEGER PRIMARY KEY,
            licence_id INTEGER NOT NULL
                REFERENCES performance_licences (id),
            chaperone_id INTEGER NOT NULL REFERENCES chaperones (id),
            performance_id INTEGER REFERENCES performances (id),
            kind TEXT NOT NULL DEFAULT 'performance'
                CHECK (kind IN ('performance', 'rehearsal', 'fitting',
                                'publicity')),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            school_absence_approved INTEGER NOT NULL DEFAULT 0
                CHECK (school_absence_approved IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'no_show',
                                  'cancelled')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_at > starts_at)
        );
        CREATE INDEX idx_young_calls_licence
            ON young_calls (licence_id, status, starts_at);
        CREATE INDEX idx_young_calls_chaperone
            ON young_calls (chaperone_id, status, starts_at);
        """,
    ),
    (
        28,
        """
        CREATE TABLE coproductions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            title TEXT NOT NULL DEFAULT '',
            agreement_ref TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'agreed', 'active', 'settling',
                                  'closed', 'cancelled')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_coproductions_production
            ON coproductions (production_id, status);

        CREATE TABLE coproduction_partners (
            id INTEGER PRIMARY KEY,
            coproduction_id INTEGER NOT NULL
                REFERENCES coproductions (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            share_bp INTEGER NOT NULL CHECK (share_bp BETWEEN 1 AND 10000),
            is_lead INTEGER NOT NULL DEFAULT 0 CHECK (is_lead IN (0, 1)),
            contact_email TEXT NOT NULL DEFAULT '',
            UNIQUE (coproduction_id, code)
        );

        CREATE TABLE coproduction_settlements (
            id INTEGER PRIMARY KEY,
            coproduction_id INTEGER NOT NULL
                REFERENCES coproductions (id),
            period_from TEXT NOT NULL,
            period_to TEXT NOT NULL,
            costs_cents INTEGER NOT NULL DEFAULT 0 CHECK (costs_cents >= 0),
            revenues_cents INTEGER NOT NULL DEFAULT 0
                CHECK (revenues_cents >= 0),
            contributions_cents INTEGER NOT NULL DEFAULT 0
                CHECK (contributions_cents >= 0),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'issued', 'paid', 'void')),
            CHECK (period_to >= period_from)
        );
        CREATE INDEX idx_settlements_coproduction
            ON coproduction_settlements (coproduction_id, status);

        CREATE TABLE coproduction_entries (
            id INTEGER PRIMARY KEY,
            coproduction_id INTEGER NOT NULL
                REFERENCES coproductions (id),
            partner_id INTEGER REFERENCES coproduction_partners (id),
            settlement_id INTEGER
                REFERENCES coproduction_settlements (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('contribution', 'cost', 'revenue')),
            category TEXT NOT NULL DEFAULT '',
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            occurred_on TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'recorded'
                CHECK (status IN ('recorded', 'void')),
            CHECK (kind != 'contribution' OR partner_id IS NOT NULL)
        );
        CREATE INDEX idx_coproduction_entries_deal
            ON coproduction_entries (coproduction_id, status, occurred_on);

        CREATE TABLE settlement_lines (
            id INTEGER PRIMARY KEY,
            settlement_id INTEGER NOT NULL
                REFERENCES coproduction_settlements (id),
            partner_id INTEGER NOT NULL
                REFERENCES coproduction_partners (id),
            share_bp INTEGER NOT NULL CHECK (share_bp BETWEEN 1 AND 10000),
            contributions_cents INTEGER NOT NULL DEFAULT 0
                CHECK (contributions_cents >= 0),
            cost_share_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_share_cents >= 0),
            revenue_share_cents INTEGER NOT NULL DEFAULT 0
                CHECK (revenue_share_cents >= 0),
            net_cents INTEGER NOT NULL DEFAULT 0,
            paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
            UNIQUE (settlement_id, partner_id)
        );

        CREATE TABLE settlement_payments (
            id INTEGER PRIMARY KEY,
            settlement_id INTEGER NOT NULL
                REFERENCES coproduction_settlements (id),
            partner_id INTEGER NOT NULL
                REFERENCES coproduction_partners (id),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            paid_on TEXT NOT NULL,
            method TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_settlement_payments_settlement
            ON settlement_payments (settlement_id, partner_id);
        """,
    ),
    (
        29,
        """
        CREATE TABLE captures (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            performance_id INTEGER REFERENCES performances (id),
            kind TEXT NOT NULL DEFAULT 'stream'
                CHECK (kind IN ('archive', 'stream', 'broadcast',
                                'educational')),
            capture_on TEXT,
            rights_from TEXT NOT NULL,
            rights_to TEXT NOT NULL,
            territory TEXT NOT NULL DEFAULT 'worldwide',
            capture_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (capture_cost_cents >= 0),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'captured', 'editing',
                                  'ready', 'released', 'withdrawn')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (rights_to >= rights_from)
        );
        CREATE INDEX idx_captures_production
            ON captures (production_id, status);

        CREATE TABLE capture_consents (
            id INTEGER PRIMARY KEY,
            capture_id INTEGER NOT NULL REFERENCES captures (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            kind TEXT NOT NULL DEFAULT 'cast'
                CHECK (kind IN ('cast', 'creative', 'musician',
                                'young_performer', 'venue')),
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'granted', 'refused')),
            decided_on TEXT,
            UNIQUE (capture_id, person_id)
        );
        CREATE INDEX idx_capture_consents_capture
            ON capture_consents (capture_id, status);

        CREATE TABLE capture_releases (
            id INTEGER PRIMARY KEY,
            capture_id INTEGER NOT NULL REFERENCES captures (id),
            platform TEXT NOT NULL,
            window_from TEXT NOT NULL,
            window_to TEXT NOT NULL,
            price_cents INTEGER NOT NULL DEFAULT 0
                CHECK (price_cents >= 0),
            house_share_bp INTEGER NOT NULL DEFAULT 7000
                CHECK (house_share_bp BETWEEN 0 AND 10000),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'live', 'ended',
                                  'takedown')),
            CHECK (window_to >= window_from)
        );
        CREATE INDEX idx_capture_releases_capture
            ON capture_releases (capture_id, status, window_from);

        CREATE TABLE streaming_sales (
            id INTEGER PRIMARY KEY,
            release_id INTEGER NOT NULL REFERENCES capture_releases (id),
            occurred_on TEXT NOT NULL,
            views INTEGER NOT NULL DEFAULT 0 CHECK (views >= 0),
            gross_cents INTEGER NOT NULL DEFAULT 0 CHECK (gross_cents >= 0),
            refunds_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refunds_cents >= 0),
            platform_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (platform_fee_cents >= 0),
            house_cents INTEGER NOT NULL DEFAULT 0 CHECK (house_cents >= 0),
            platform_cents INTEGER NOT NULL DEFAULT 0
                CHECK (platform_cents >= 0)
        );
        CREATE INDEX idx_streaming_sales_release
            ON streaming_sales (release_id, occurred_on);
        """,
    ),
    (
        30,
        """
        CREATE TABLE pricing_policies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved', 'active',
                                  'retired')),
            effective_from TEXT NOT NULL,
            effective_to TEXT NOT NULL,
            max_uplift_bp INTEGER NOT NULL DEFAULT 5000
                CHECK (max_uplift_bp BETWEEN 0 AND 20000),
            max_discount_bp INTEGER NOT NULL DEFAULT 5000
                CHECK (max_discount_bp BETWEEN 0 AND 10000),
            min_price_cents INTEGER
                CHECK (min_price_cents IS NULL OR min_price_cents >= 0),
            max_price_cents INTEGER
                CHECK (max_price_cents IS NULL OR max_price_cents >= 0),
            created_by TEXT NOT NULL DEFAULT '',
            approved_by TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (effective_to >= effective_from),
            CHECK (max_price_cents IS NULL OR min_price_cents IS NULL
                   OR max_price_cents >= min_price_cents)
        );
        CREATE INDEX idx_pricing_policies_production
            ON pricing_policies (production_id, status);

        CREATE TABLE pricing_rules (
            id INTEGER PRIMARY KEY,
            policy_id INTEGER NOT NULL REFERENCES pricing_policies (id),
            ticket_class_id INTEGER REFERENCES ticket_classes (id),
            min_occupancy_bp INTEGER NOT NULL
                CHECK (min_occupancy_bp BETWEEN 0 AND 10000),
            max_occupancy_bp INTEGER
                CHECK (max_occupancy_bp IS NULL
                       OR max_occupancy_bp BETWEEN 0 AND 10000),
            adjustment_bp INTEGER NOT NULL
                CHECK (adjustment_bp BETWEEN -10000 AND 20000
                       AND adjustment_bp != 0),
            priority INTEGER NOT NULL DEFAULT 0,
            floor_cents INTEGER
                CHECK (floor_cents IS NULL OR floor_cents >= 0),
            cap_cents INTEGER
                CHECK (cap_cents IS NULL OR cap_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (max_occupancy_bp IS NULL
                   OR max_occupancy_bp >= min_occupancy_bp),
            CHECK (cap_cents IS NULL OR floor_cents IS NULL
                   OR cap_cents >= floor_cents)
        );
        CREATE INDEX idx_pricing_rules_policy
            ON pricing_rules (policy_id, priority);

        CREATE TABLE price_adjustments (
            id INTEGER PRIMARY KEY,
            policy_id INTEGER NOT NULL REFERENCES pricing_policies (id),
            rule_id INTEGER REFERENCES pricing_rules (id),
            performance_id INTEGER NOT NULL
                REFERENCES performances (id),
            ticket_class_id INTEGER NOT NULL
                REFERENCES ticket_classes (id),
            base_price_cents INTEGER NOT NULL
                CHECK (base_price_cents >= 0),
            adjusted_price_cents INTEGER NOT NULL
                CHECK (adjusted_price_cents >= 0),
            occupancy_bp INTEGER NOT NULL
                CHECK (occupancy_bp BETWEEN 0 AND 10000),
            status TEXT NOT NULL DEFAULT 'applied'
                CHECK (status IN ('applied', 'superseded', 'reverted')),
            applied_by TEXT NOT NULL DEFAULT '',
            applied_at TEXT NOT NULL DEFAULT '',
            reverted_by TEXT NOT NULL DEFAULT '',
            reverted_at TEXT
        );
        CREATE INDEX idx_price_adjustments_performance
            ON price_adjustments (performance_id, ticket_class_id, status);
        CREATE INDEX idx_price_adjustments_policy
            ON price_adjustments (policy_id, status);
        CREATE UNIQUE INDEX idx_price_adjustments_live
            ON price_adjustments (performance_id, ticket_class_id)
            WHERE status = 'applied';
        """,
    ),
    (
        31,
        """
        CREATE TABLE cover_terms (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL UNIQUE
                REFERENCES productions (id),
            understudy_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (understudy_fee_cents >= 0),
            alternate_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (alternate_fee_cents >= 0),
            swing_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (swing_fee_cents >= 0),
            emergency_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (emergency_fee_cents >= 0),
            notice_hours INTEGER NOT NULL DEFAULT 0
                CHECK (notice_hours >= 0),
            max_covers_per_week INTEGER NOT NULL DEFAULT 0
                CHECK (max_covers_per_week >= 0)
        );

        CREATE TABLE cover_absences (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL
                REFERENCES performances (id),
            role_id INTEGER NOT NULL REFERENCES roles (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            reason TEXT NOT NULL DEFAULT 'illness'
                CHECK (reason IN ('illness', 'injury', 'personal',
                                  'emergency', 'other')),
            status TEXT NOT NULL DEFAULT 'reported'
                CHECK (status IN ('reported', 'covered', 'uncovered',
                                  'cancelled')),
            reported_by TEXT NOT NULL DEFAULT '',
            reported_at TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_cover_absences_performance
            ON cover_absences (performance_id, status);
        CREATE UNIQUE INDEX idx_cover_absences_live
            ON cover_absences (performance_id, role_id)
            WHERE status != 'cancelled';

        CREATE TABLE cover_assignments (
            id INTEGER PRIMARY KEY,
            absence_id INTEGER NOT NULL REFERENCES cover_absences (id),
            performance_id INTEGER NOT NULL
                REFERENCES performances (id),
            role_id INTEGER NOT NULL REFERENCES roles (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            casting_id INTEGER REFERENCES casting (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('understudy', 'alternate', 'swing',
                                'emergency')),
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            emergency INTEGER NOT NULL DEFAULT 0
                CHECK (emergency IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'assigned'
                CHECK (status IN ('assigned', 'confirmed', 'performed',
                                  'cancelled', 'no_show')),
            assigned_by TEXT NOT NULL DEFAULT '',
            assigned_at TEXT NOT NULL DEFAULT '',
            confirmed_at TEXT,
            paid_on TEXT,
            paid_by TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_cover_assignments_performance
            ON cover_assignments (performance_id, status);
        CREATE INDEX idx_cover_assignments_person
            ON cover_assignments (person_id, status);
        CREATE UNIQUE INDEX idx_cover_assignments_live_absence
            ON cover_assignments (absence_id)
            WHERE status IN ('assigned', 'confirmed', 'performed');
        CREATE UNIQUE INDEX idx_cover_assignments_live_person
            ON cover_assignments (performance_id, person_id)
            WHERE status IN ('assigned', 'confirmed', 'performed');
        """,
    ),
    (
        32,
        """
        CREATE TABLE waitlist_policies (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL UNIQUE
                REFERENCES productions (id),
            offer_window_minutes INTEGER NOT NULL DEFAULT 120
                CHECK (offer_window_minutes BETWEEN 5 AND 10080),
            return_fee_bp INTEGER NOT NULL DEFAULT 0
                CHECK (return_fee_bp BETWEEN 0 AND 5000)
        );

        CREATE TABLE ticket_returns (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL
                REFERENCES performances (id),
            ticket_class_id INTEGER NOT NULL
                REFERENCES ticket_classes (id),
            seat_id INTEGER NOT NULL REFERENCES seats (id),
            source_ticket_id INTEGER NOT NULL UNIQUE
                REFERENCES tickets (id),
            source_order_id INTEGER NOT NULL REFERENCES orders (id),
            price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
            credit_cents INTEGER NOT NULL CHECK (credit_cents >= 0),
            status TEXT NOT NULL DEFAULT 'pooled'
                CHECK (status IN ('pooled', 'offered', 'allocated',
                                  'withdrawn')),
            returned_by TEXT NOT NULL DEFAULT '',
            returned_at TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_ticket_returns_pool
            ON ticket_returns (performance_id, status, ticket_class_id);

        CREATE TABLE waitlist_entries (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL
                REFERENCES performances (id),
            ticket_class_id INTEGER REFERENCES ticket_classes (id),
            patron_name TEXT NOT NULL,
            patron_email TEXT NOT NULL DEFAULT '',
            party_size INTEGER NOT NULL CHECK (party_size BETWEEN 1 AND 20),
            max_price_cents INTEGER
                CHECK (max_price_cents IS NULL OR max_price_cents >= 0),
            needs_accessible INTEGER NOT NULL DEFAULT 0
                CHECK (needs_accessible IN (0, 1)),
            tier TEXT NOT NULL DEFAULT 'public'
                CHECK (tier IN ('member', 'subscriber', 'public')),
            status TEXT NOT NULL DEFAULT 'waiting'
                CHECK (status IN ('waiting', 'offered', 'fulfilled',
                                  'cancelled')),
            joined_at TEXT NOT NULL DEFAULT '',
            declines INTEGER NOT NULL DEFAULT 0 CHECK (declines >= 0),
            expiries INTEGER NOT NULL DEFAULT 0 CHECK (expiries >= 0),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_waitlist_entries_queue
            ON waitlist_entries (performance_id, status, tier, joined_at);

        CREATE TABLE waitlist_offers (
            id INTEGER PRIMARY KEY,
            entry_id INTEGER NOT NULL REFERENCES waitlist_entries (id),
            performance_id INTEGER NOT NULL
                REFERENCES performances (id),
            ticket_class_id INTEGER NOT NULL
                REFERENCES ticket_classes (id),
            total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
            status TEXT NOT NULL DEFAULT 'offered'
                CHECK (status IN ('offered', 'accepted', 'declined',
                                  'expired')),
            offered_at TEXT NOT NULL DEFAULT '',
            expires_at TEXT NOT NULL DEFAULT '',
            responded_at TEXT,
            order_id INTEGER REFERENCES orders (id)
        );
        CREATE INDEX idx_waitlist_offers_live
            ON waitlist_offers (performance_id, status, expires_at);
        CREATE UNIQUE INDEX idx_waitlist_offers_live_entry
            ON waitlist_offers (entry_id) WHERE status = 'offered';

        CREATE TABLE waitlist_offer_returns (
            offer_id INTEGER NOT NULL REFERENCES waitlist_offers (id),
            return_id INTEGER NOT NULL REFERENCES ticket_returns (id),
            PRIMARY KEY (offer_id, return_id)
        );
        CREATE INDEX idx_waitlist_offer_returns_return
            ON waitlist_offer_returns (return_id);
        """,
    ),
    (
        33,
        """
        CREATE TABLE choreo_coordinators (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL REFERENCES people (id),
            kind TEXT NOT NULL CHECK (kind IN ('fight', 'intimacy', 'stunt')),
            certified_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            certifying_body TEXT NOT NULL DEFAULT '',
            CHECK (expires_on >= certified_on)
        );
        CREATE INDEX idx_choreo_coordinators_person
            ON choreo_coordinators (person_id, kind, expires_on);

        CREATE TABLE choreo_sequences (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('fight', 'intimacy', 'stunt')),
            risk TEXT NOT NULL DEFAULT 'medium'
                CHECK (risk IN ('low', 'medium', 'high')),
            coordinator_person_id INTEGER REFERENCES people (id),
            check_window_days INTEGER NOT NULL DEFAULT 7
                CHECK (check_window_days BETWEEN 1 AND 90),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'active', 'suspended', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (production_id, code)
        );
        CREATE INDEX idx_choreo_sequences_production
            ON choreo_sequences (production_id, status);

        CREATE TABLE choreo_participants (
            id INTEGER PRIMARY KEY,
            sequence_id INTEGER NOT NULL REFERENCES choreo_sequences (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            role_id INTEGER REFERENCES roles (id),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'removed'))
        );
        CREATE UNIQUE INDEX idx_choreo_participants_live
            ON choreo_participants (sequence_id, person_id)
            WHERE status = 'active';

        CREATE TABLE choreo_consents (
            id INTEGER PRIMARY KEY,
            sequence_id INTEGER NOT NULL REFERENCES choreo_sequences (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            status TEXT NOT NULL DEFAULT 'granted'
                CHECK (status IN ('granted', 'withdrawn')),
            granted_at TEXT NOT NULL DEFAULT '',
            withdrawn_at TEXT,
            witness TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_choreo_consents_person
            ON choreo_consents (sequence_id, person_id, id);

        CREATE TABLE choreo_checks (
            id INTEGER PRIMARY KEY,
            sequence_id INTEGER NOT NULL REFERENCES choreo_sequences (id),
            performance_id INTEGER REFERENCES performances (id),
            scheduled_for TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'passed', 'failed', 'cancelled')),
            checked_by_person_id INTEGER REFERENCES people (id),
            checked_at TEXT,
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_choreo_checks_sequence
            ON choreo_checks (sequence_id, status, checked_at);

        CREATE TABLE choreo_incidents (
            id INTEGER PRIMARY KEY,
            sequence_id INTEGER NOT NULL REFERENCES choreo_sequences (id),
            performance_id INTEGER REFERENCES performances (id),
            occurred_at TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'minor'
                CHECK (severity IN ('minor', 'major')),
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            reported_by TEXT NOT NULL DEFAULT '',
            resolution TEXT NOT NULL DEFAULT '',
            closed_by TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_choreo_incidents_sequence
            ON choreo_incidents (sequence_id, status, severity);
        """,
    ),
    (
        34,
        """
        CREATE TABLE music_hire_agreements (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            publisher TEXT NOT NULL,
            per_performance_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (per_performance_fee_cents >= 0),
            parts_rental_cents INTEGER NOT NULL DEFAULT 0
                CHECK (parts_rental_cents >= 0),
            deposit_cents INTEGER NOT NULL DEFAULT 0
                CHECK (deposit_cents >= 0),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'active', 'closed', 'cancelled')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on),
            UNIQUE (production_id, code)
        );
        CREATE INDEX idx_music_hire_agreements_production
            ON music_hire_agreements (production_id, status);

        CREATE TABLE music_hire_parts (
            agreement_id INTEGER NOT NULL
                REFERENCES music_hire_agreements (id),
            part_id INTEGER NOT NULL REFERENCES music_parts (id),
            PRIMARY KEY (agreement_id, part_id)
        );
        CREATE INDEX idx_music_hire_parts_part ON music_hire_parts (part_id);

        CREATE TABLE music_hire_charges (
            id INTEGER PRIMARY KEY,
            agreement_id INTEGER NOT NULL
                REFERENCES music_hire_agreements (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('per_performance', 'parts_rental',
                                'damage', 'loss', 'other')),
            performance_id INTEGER REFERENCES performances (id),
            issue_id INTEGER REFERENCES music_part_issues (id),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            charged_on TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_music_hire_charges_agreement
            ON music_hire_charges (agreement_id, kind);
        CREATE UNIQUE INDEX idx_music_hire_charges_performance
            ON music_hire_charges (agreement_id, performance_id)
            WHERE kind = 'per_performance';
        CREATE UNIQUE INDEX idx_music_hire_charges_rental
            ON music_hire_charges (agreement_id)
            WHERE kind = 'parts_rental';

        CREATE TABLE music_hire_payments (
            id INTEGER PRIMARY KEY,
            agreement_id INTEGER NOT NULL
                REFERENCES music_hire_agreements (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('deposit', 'payment', 'deposit_applied',
                                'deposit_refund')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            paid_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_music_hire_payments_agreement
            ON music_hire_payments (agreement_id, kind);
        """,
    ),
    (
        35,
        """
        CREATE TABLE note_sessions (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'rehearsal'
                CHECK (kind IN ('rehearsal', 'tech', 'preview',
                                'performance', 'general')),
            held_on TEXT NOT NULL,
            performance_id INTEGER REFERENCES performances (id),
            led_by_id INTEGER REFERENCES people (id),
            summary TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'issued', 'closed')),
            UNIQUE (production_id, code)
        );
        CREATE INDEX idx_note_sessions_production
            ON note_sessions (production_id, status, held_on);

        CREATE TABLE production_notes (
            id INTEGER PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES note_sessions (id),
            number INTEGER NOT NULL CHECK (number >= 1),
            department TEXT NOT NULL
                CHECK (department IN ('acting', 'lighting', 'sound', 'set',
                    'costume', 'props', 'stage_management', 'music',
                    'choreography', 'front_of_house', 'other')),
            severity TEXT NOT NULL DEFAULT 'minor'
                CHECK (severity IN ('info', 'minor', 'major', 'show_stopper')),
            text TEXT NOT NULL,
            assignee_id INTEGER REFERENCES people (id),
            scene_id INTEGER REFERENCES scenes (id),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'acknowledged', 'actioned',
                                  'verified', 'wont_fix')),
            raised_by TEXT NOT NULL DEFAULT '',
            acknowledged_by TEXT NOT NULL DEFAULT '',
            acknowledged_on TEXT,
            actioned_by TEXT NOT NULL DEFAULT '',
            actioned_on TEXT,
            verified_by TEXT NOT NULL DEFAULT '',
            verified_on TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            UNIQUE (session_id, number)
        );
        CREATE INDEX idx_production_notes_session
            ON production_notes (session_id, status, severity);
        CREATE INDEX idx_production_notes_assignee
            ON production_notes (assignee_id, status, due_on);
        """,
    ),
    (
        36,
        """
        CREATE TABLE rig_positions (
            id INTEGER PRIMARY KEY,
            stage_id INTEGER NOT NULL REFERENCES stages (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'lx_bar'
                CHECK (kind IN ('foh_bar', 'lx_bar', 'boom', 'ladder',
                                'floor', 'practical', 'other')),
            capacity INTEGER NOT NULL DEFAULT 0 CHECK (capacity >= 0),
            max_load_grams INTEGER NOT NULL DEFAULT 0
                CHECK (max_load_grams >= 0),
            UNIQUE (stage_id, code)
        );
        CREATE INDEX idx_rig_positions_stage ON rig_positions (stage_id);

        CREATE TABLE fixtures (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            fixture_type TEXT NOT NULL
                CHECK (fixture_type IN ('profile', 'fresnel', 'par',
                    'led_wash', 'led_profile', 'moving_head', 'cyc',
                    'followspot', 'practical', 'other')),
            wattage INTEGER NOT NULL CHECK (wattage > 0),
            weight_grams INTEGER NOT NULL DEFAULT 0
                CHECK (weight_grams >= 0),
            dmx_footprint INTEGER NOT NULL DEFAULT 1
                CHECK (dmx_footprint BETWEEN 1 AND 512),
            make_model TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'available'
                CHECK (status IN ('available', 'faulty', 'retired')),
            status_note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_fixtures_status ON fixtures (status);

        CREATE TABLE dimmer_circuits (
            id INTEGER PRIMARY KEY,
            stage_id INTEGER NOT NULL REFERENCES stages (id),
            code TEXT NOT NULL,
            amp_rating INTEGER NOT NULL CHECK (amp_rating > 0),
            voltage INTEGER NOT NULL DEFAULT 230 CHECK (voltage > 0),
            UNIQUE (stage_id, code)
        );
        CREATE INDEX idx_dimmer_circuits_stage ON dimmer_circuits (stage_id);

        CREATE TABLE rig_items (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            fixture_id INTEGER NOT NULL REFERENCES fixtures (id),
            position_id INTEGER NOT NULL REFERENCES rig_positions (id),
            channel INTEGER NOT NULL CHECK (channel >= 1),
            universe INTEGER NOT NULL DEFAULT 1
                CHECK (universe BETWEEN 1 AND 64),
            dmx_address INTEGER
                CHECK (dmx_address IS NULL OR dmx_address BETWEEN 1 AND 512),
            circuit_id INTEGER REFERENCES dimmer_circuits (id),
            colour TEXT NOT NULL DEFAULT '',
            purpose TEXT NOT NULL DEFAULT '',
            UNIQUE (production_id, channel),
            UNIQUE (production_id, fixture_id)
        );
        CREATE INDEX idx_rig_items_production
            ON rig_items (production_id, universe, dmx_address);
        CREATE INDEX idx_rig_items_position ON rig_items (position_id);
        CREATE INDEX idx_rig_items_circuit ON rig_items (circuit_id);

        CREATE TABLE rig_focus_checks (
            id INTEGER PRIMARY KEY,
            rig_item_id INTEGER NOT NULL REFERENCES rig_items (id),
            checked_on TEXT NOT NULL,
            result TEXT NOT NULL DEFAULT 'ok'
                CHECK (result IN ('ok', 'adjusted', 'faulty')),
            note TEXT NOT NULL DEFAULT '',
            checked_by TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_rig_focus_checks_item
            ON rig_focus_checks (rig_item_id, checked_on);
        """,
    ),
    (
        37,
        """
        CREATE TABLE trips (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            purpose TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            per_diem_cents INTEGER NOT NULL DEFAULT 0
                CHECK (per_diem_cents >= 0),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'confirmed', 'completed',
                                  'cancelled')),
            CHECK (ends_on >= starts_on),
            UNIQUE (production_id, code)
        );
        CREATE INDEX idx_trips_production ON trips (production_id, status);

        CREATE TABLE travel_legs (
            id INTEGER PRIMARY KEY,
            trip_id INTEGER NOT NULL REFERENCES trips (id),
            code TEXT NOT NULL,
            mode TEXT NOT NULL
                CHECK (mode IN ('rail', 'coach', 'flight', 'ferry',
                                'minibus')),
            from_place TEXT NOT NULL,
            to_place TEXT NOT NULL,
            departs_at TEXT NOT NULL,
            arrives_at TEXT NOT NULL,
            capacity INTEGER NOT NULL DEFAULT 0 CHECK (capacity >= 0),
            fare_cents INTEGER NOT NULL DEFAULT 0 CHECK (fare_cents >= 0),
            carrier TEXT NOT NULL DEFAULT '',
            reference TEXT NOT NULL DEFAULT '',
            CHECK (arrives_at > departs_at),
            UNIQUE (trip_id, code)
        );
        CREATE INDEX idx_travel_legs_trip ON travel_legs (trip_id, departs_at);

        CREATE TABLE leg_passengers (
            id INTEGER PRIMARY KEY,
            leg_id INTEGER NOT NULL REFERENCES travel_legs (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            seat TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'booked'
                CHECK (status IN ('booked', 'checked_in', 'no_show',
                                  'cancelled'))
        );
        CREATE INDEX idx_leg_passengers_leg
            ON leg_passengers (leg_id, status);
        CREATE INDEX idx_leg_passengers_person
            ON leg_passengers (person_id, status);

        CREATE TABLE lodging_blocks (
            id INTEGER PRIMARY KEY,
            trip_id INTEGER NOT NULL REFERENCES trips (id),
            code TEXT NOT NULL,
            hotel TEXT NOT NULL,
            checkin_on TEXT NOT NULL,
            checkout_on TEXT NOT NULL,
            CHECK (checkout_on > checkin_on),
            UNIQUE (trip_id, code)
        );
        CREATE INDEX idx_lodging_blocks_trip ON lodging_blocks (trip_id);

        CREATE TABLE lodging_rooms (
            id INTEGER PRIMARY KEY,
            block_id INTEGER NOT NULL REFERENCES lodging_blocks (id),
            code TEXT NOT NULL,
            capacity INTEGER NOT NULL CHECK (capacity >= 1),
            nightly_cents INTEGER NOT NULL DEFAULT 0
                CHECK (nightly_cents >= 0),
            room_type TEXT NOT NULL DEFAULT 'twin',
            UNIQUE (block_id, code)
        );
        CREATE INDEX idx_lodging_rooms_block ON lodging_rooms (block_id);

        CREATE TABLE room_assignments (
            id INTEGER PRIMARY KEY,
            room_id INTEGER NOT NULL REFERENCES lodging_rooms (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            from_on TEXT NOT NULL,
            to_on TEXT NOT NULL,
            CHECK (to_on > from_on)
        );
        CREATE INDEX idx_room_assignments_room
            ON room_assignments (room_id, from_on, to_on);
        CREATE INDEX idx_room_assignments_person
            ON room_assignments (person_id, from_on, to_on);

        CREATE TABLE per_diem_payments (
            id INTEGER PRIMARY KEY,
            trip_id INTEGER NOT NULL REFERENCES trips (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            paid_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_per_diem_payments_trip
            ON per_diem_payments (trip_id, person_id);
        """,
    ),
    (
        38,
        """
        CREATE TABLE group_contracts (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            organisation TEXT NOT NULL,
            contact_name TEXT NOT NULL,
            contact_email TEXT NOT NULL,
            ticket_class_id INTEGER NOT NULL REFERENCES ticket_classes (id),
            seats_contracted INTEGER NOT NULL CHECK (seats_contracted >= 10),
            price_per_seat_cents INTEGER NOT NULL
                CHECK (price_per_seat_cents > 0),
            deposit_bp INTEGER NOT NULL DEFAULT 2500
                CHECK (deposit_bp BETWEEN 0 AND 10000),
            attrition_bp INTEGER NOT NULL DEFAULT 8000
                CHECK (attrition_bp BETWEEN 0 AND 10000),
            final_count_deadline TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'signed', 'finalised',
                                  'settled', 'cancelled')),
            signed_on TEXT,
            finalised_on TEXT,
            settled_on TEXT,
            cancelled_on TEXT,
            cancellation_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cancellation_fee_cents >= 0),
            UNIQUE (production_id, code)
        );
        CREATE INDEX idx_group_contracts_production
            ON group_contracts (production_id, status);
        CREATE INDEX idx_group_contracts_deadline
            ON group_contracts (status, final_count_deadline);

        CREATE TABLE group_contract_performances (
            id INTEGER PRIMARY KEY,
            contract_id INTEGER NOT NULL REFERENCES group_contracts (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            seats_allocated INTEGER NOT NULL CHECK (seats_allocated > 0),
            final_seats INTEGER
                CHECK (final_seats IS NULL OR final_seats >= 0),
            CHECK (final_seats IS NULL OR final_seats <= seats_allocated),
            UNIQUE (contract_id, performance_id)
        );
        CREATE INDEX idx_group_allocations_contract
            ON group_contract_performances (contract_id);
        CREATE INDEX idx_group_allocations_performance
            ON group_contract_performances (performance_id);

        CREATE TABLE group_payments (
            id INTEGER PRIMARY KEY,
            contract_id INTEGER NOT NULL REFERENCES group_contracts (id),
            kind TEXT NOT NULL CHECK (kind IN ('payment', 'refund')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            paid_on TEXT NOT NULL,
            method TEXT NOT NULL DEFAULT 'bank_transfer'
                CHECK (method IN ('card', 'bank_transfer', 'cash',
                                  'cheque', 'other')),
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_group_payments_contract
            ON group_payments (contract_id, paid_on);
        """,
    ),
    (
        39,
        """
        CREATE TABLE access_providers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            prep_minutes INTEGER NOT NULL DEFAULT 60
                CHECK (prep_minutes BETWEEN 0 AND 720),
            turnaround_minutes INTEGER NOT NULL DEFAULT 30
                CHECK (turnaround_minutes BETWEEN 0 AND 720),
            min_lead_days INTEGER NOT NULL DEFAULT 7
                CHECK (min_lead_days BETWEEN 0 AND 365),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive'))
        );

        CREATE TABLE access_provider_kinds (
            provider_id INTEGER NOT NULL REFERENCES access_providers (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('captioned', 'audio_described',
                                'sign_language', 'relaxed', 'touch_tour',
                                'large_print', 'hearing_loop')),
            PRIMARY KEY (provider_id, kind)
        );
        CREATE INDEX idx_access_provider_kinds_kind
            ON access_provider_kinds (kind, provider_id);

        CREATE TABLE access_provider_bookings (
            id INTEGER PRIMARY KEY,
            provision_id INTEGER NOT NULL
                REFERENCES access_provisions (id),
            provider_id INTEGER NOT NULL REFERENCES access_providers (id),
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            status TEXT NOT NULL DEFAULT 'requested'
                CHECK (status IN ('requested', 'confirmed', 'delivered',
                                  'cancelled')),
            booked_at TEXT NOT NULL,
            cancellation_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cancellation_fee_cents >= 0),
            invoiced_on TEXT,
            invoice_reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_access_bookings_provider
            ON access_provider_bookings (provider_id, status);
        CREATE INDEX idx_access_bookings_provision
            ON access_provider_bookings (provision_id, status);

        CREATE TABLE access_provider_payments (
            id INTEGER PRIMARY KEY,
            booking_id INTEGER NOT NULL
                REFERENCES access_provider_bookings (id),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            paid_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_access_payments_booking
            ON access_provider_payments (booking_id, paid_on);

        CREATE TABLE access_coverage_targets (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('captioned', 'audio_described',
                                'sign_language', 'relaxed', 'touch_tour',
                                'large_print', 'hearing_loop')),
            target_bp INTEGER NOT NULL
                CHECK (target_bp BETWEEN 0 AND 10000),
            UNIQUE (production_id, kind)
        );
        """,
    ),
    (
        40,
        """
        CREATE TABLE patron_cases (
            id INTEGER PRIMARY KEY,
            reference TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL
                CHECK (kind IN ('complaint', 'compliment', 'enquiry',
                                'incident', 'access_issue')),
            category TEXT NOT NULL
                CHECK (category IN ('box_office', 'seating', 'facilities',
                                    'performance', 'staff', 'access',
                                    'pricing', 'other')),
            channel TEXT NOT NULL
                CHECK (channel IN ('email', 'phone', 'in_person',
                                   'social', 'letter')),
            patron_name TEXT NOT NULL,
            patron_email TEXT NOT NULL,
            subject TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            severity TEXT NOT NULL DEFAULT 'normal'
                CHECK (severity IN ('low', 'normal', 'high', 'critical')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'acknowledged', 'in_progress',
                                  'resolved', 'closed')),
            performance_id INTEGER REFERENCES performances (id),
            order_reference TEXT NOT NULL DEFAULT '',
            assignee_person_id INTEGER REFERENCES people (id),
            opened_at TEXT NOT NULL,
            first_response_due TEXT NOT NULL,
            resolution_due TEXT NOT NULL,
            first_responded_at TEXT,
            resolved_at TEXT,
            closed_at TEXT,
            escalated_at TEXT,
            resolution_summary TEXT NOT NULL DEFAULT '',
            compensation_kind TEXT NOT NULL DEFAULT 'none'
                CHECK (compensation_kind IN ('none', 'voucher', 'refund',
                                             'credit', 'gift')),
            compensation_cents INTEGER NOT NULL DEFAULT 0
                CHECK (compensation_cents >= 0),
            reopened_count INTEGER NOT NULL DEFAULT 0
                CHECK (reopened_count >= 0),
            satisfaction_score INTEGER
                CHECK (satisfaction_score IS NULL
                       OR satisfaction_score BETWEEN 1 AND 5)
        );
        CREATE INDEX idx_patron_cases_status
            ON patron_cases (status, resolution_due);
        CREATE INDEX idx_patron_cases_email
            ON patron_cases (patron_email, category, performance_id);
        CREATE INDEX idx_patron_cases_assignee
            ON patron_cases (assignee_person_id, status);
        CREATE INDEX idx_patron_cases_performance
            ON patron_cases (performance_id);

        CREATE TABLE patron_case_events (
            id INTEGER PRIMARY KEY,
            case_id INTEGER NOT NULL REFERENCES patron_cases (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('note', 'response', 'assignment',
                                'escalation', 'status')),
            body TEXT NOT NULL,
            at TEXT NOT NULL,
            author TEXT NOT NULL
        );
        CREATE INDEX idx_patron_events_case
            ON patron_case_events (case_id, at, id);
        """,
    ),
    (
        41,
        """
        CREATE TABLE media_outlets (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('newspaper', 'magazine', 'broadcast',
                                'online', 'podcast', 'blog')),
            reach_tier TEXT NOT NULL DEFAULT 'regional'
                CHECK (reach_tier IN ('national', 'regional', 'local',
                                      'trade')),
            website TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive'))
        );

        CREATE TABLE press_contacts (
            id INTEGER PRIMARY KEY,
            outlet_id INTEGER NOT NULL REFERENCES media_outlets (id),
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL DEFAULT 'critic'
                CHECK (role IN ('critic', 'editor', 'photographer',
                                'producer', 'presenter')),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive'))
        );
        CREATE INDEX idx_press_contacts_outlet
            ON press_contacts (outlet_id, status);

        CREATE TABLE press_allocations (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL UNIQUE
                REFERENCES performances (id),
            seat_cap INTEGER NOT NULL CHECK (seat_cap > 0),
            rsvp_deadline TEXT NOT NULL,
            embargo_until TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE press_invitations (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL
                REFERENCES performances (id),
            contact_id INTEGER NOT NULL REFERENCES press_contacts (id),
            seats INTEGER NOT NULL DEFAULT 1
                CHECK (seats BETWEEN 1 AND 4),
            status TEXT NOT NULL DEFAULT 'invited'
                CHECK (status IN ('invited', 'accepted', 'declined',
                                  'attended', 'no_show', 'cancelled')),
            invited_at TEXT NOT NULL,
            responded_at TEXT,
            attended_at TEXT,
            ticket_reference TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_press_invites_performance
            ON press_invitations (performance_id, status);
        CREATE INDEX idx_press_invites_contact
            ON press_invitations (contact_id, status);
        CREATE UNIQUE INDEX idx_press_invite_live
            ON press_invitations (performance_id, contact_id)
            WHERE status IN ('invited', 'accepted', 'attended');

        CREATE TABLE critic_reviews (
            id INTEGER PRIMARY KEY,
            invitation_id INTEGER NOT NULL UNIQUE
                REFERENCES press_invitations (id),
            published_at TEXT NOT NULL,
            rating_half INTEGER
                CHECK (rating_half IS NULL
                       OR rating_half BETWEEN 0 AND 10),
            verdict TEXT NOT NULL
                CHECK (verdict IN ('rave', 'positive', 'mixed',
                                   'negative', 'pan')),
            headline TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            embargo_breached INTEGER NOT NULL DEFAULT 0
                CHECK (embargo_breached IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'published'
                CHECK (status IN ('published', 'retracted')),
            retracted_at TEXT,
            retraction_reason TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_critic_reviews_published
            ON critic_reviews (status, published_at);

        CREATE TABLE pull_quotes (
            id INTEGER PRIMARY KEY,
            review_id INTEGER NOT NULL REFERENCES critic_reviews (id),
            quote TEXT NOT NULL,
            attribution TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'approved', 'rejected',
                                  'in_use', 'retired')),
            approved_by TEXT NOT NULL DEFAULT '',
            approved_at TEXT,
            used_in TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_pull_quotes_review
            ON pull_quotes (review_id, status);
        """,
    ),
    (
        42,
        """
        CREATE TABLE dressing_rooms (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('star', 'principal', 'ensemble',
                                'quick_change', 'wig_makeup', 'wardrobe')),
            stations INTEGER NOT NULL CHECK (stations BETWEEN 1 AND 60),
            floor_label TEXT NOT NULL DEFAULT '',
            accessible INTEGER NOT NULL DEFAULT 0
                CHECK (accessible IN (0, 1)),
            has_shower INTEGER NOT NULL DEFAULT 0
                CHECK (has_shower IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'retired')),
            UNIQUE (venue_id, code)
        );
        CREATE INDEX idx_dressing_rooms_venue
            ON dressing_rooms (venue_id, status);

        CREATE TABLE dressing_allocations (
            id INTEGER PRIMARY KEY,
            room_id INTEGER NOT NULL REFERENCES dressing_rooms (id),
            production_id INTEGER NOT NULL REFERENCES productions (id),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            exclusive INTEGER NOT NULL DEFAULT 0
                CHECK (exclusive IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'confirmed', 'released',
                                  'cancelled')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on)
        );
        CREATE INDEX idx_dressing_alloc_room
            ON dressing_allocations (room_id, status, starts_on);
        CREATE INDEX idx_dressing_alloc_production
            ON dressing_allocations (production_id, status);

        CREATE TABLE dressing_occupants (
            id INTEGER PRIMARY KEY,
            allocation_id INTEGER NOT NULL
                REFERENCES dressing_allocations (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            billing TEXT NOT NULL DEFAULT 'ensemble'
                CHECK (billing IN ('principal', 'ensemble', 'creative',
                                   'crew', 'guest')),
            station_label TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (allocation_id, person_id)
        );
        CREATE INDEX idx_dressing_occupants_person
            ON dressing_occupants (person_id);
        CREATE INDEX idx_dressing_occupants_allocation
            ON dressing_occupants (allocation_id);

        CREATE TABLE dressing_turnovers (
            id INTEGER PRIMARY KEY,
            room_id INTEGER NOT NULL REFERENCES dressing_rooms (id),
            allocation_id INTEGER REFERENCES dressing_allocations (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('clean', 'inspect', 'repair', 'reset')),
            scheduled_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'done', 'failed', 'waived')),
            completed_on TEXT,
            completed_by TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_dressing_turnovers_room
            ON dressing_turnovers (room_id, status, scheduled_on);

        CREATE TABLE dressing_keys (
            id INTEGER PRIMARY KEY,
            room_id INTEGER NOT NULL REFERENCES dressing_rooms (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            issued_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            returned_on TEXT,
            status TEXT NOT NULL DEFAULT 'issued'
                CHECK (status IN ('issued', 'returned', 'lost')),
            deposit_cents INTEGER NOT NULL DEFAULT 0
                CHECK (deposit_cents >= 0),
            forfeited_cents INTEGER NOT NULL DEFAULT 0
                CHECK (forfeited_cents >= 0),
            CHECK (due_on >= issued_on)
        );
        CREATE INDEX idx_dressing_keys_person
            ON dressing_keys (person_id, status);
        CREATE INDEX idx_dressing_keys_room
            ON dressing_keys (room_id, status);
        """,
    ),
    (
        43,
        """
        CREATE TABLE scenic_workshops (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('carpentry', 'paint', 'metalwork',
                                'props', 'combined')),
            bench_capacity INTEGER NOT NULL
                CHECK (bench_capacity BETWEEN 1 AND 100),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'closed')),
            UNIQUE (venue_id, code)
        );
        CREATE INDEX idx_scenic_workshops_venue
            ON scenic_workshops (venue_id, status);

        CREATE TABLE scenic_elements (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            workshop_id INTEGER REFERENCES scenic_workshops (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('flat', 'platform', 'staircase', 'door',
                                'window', 'furniture_piece', 'flown_piece',
                                'revolve_section', 'truck', 'wall', 'other')),
            status TEXT NOT NULL DEFAULT 'designed'
                CHECK (status IN ('designed', 'in_build', 'painting',
                                  'ready', 'installed', 'struck', 'stored',
                                  'disposed', 'cancelled')),
            estimated_cents INTEGER NOT NULL DEFAULT 0
                CHECK (estimated_cents >= 0),
            width_mm INTEGER NOT NULL DEFAULT 0 CHECK (width_mm >= 0),
            depth_mm INTEGER NOT NULL DEFAULT 0 CHECK (depth_mm >= 0),
            height_mm INTEGER NOT NULL DEFAULT 0 CHECK (height_mm >= 0),
            weight_grams INTEGER NOT NULL DEFAULT 0
                CHECK (weight_grams >= 0),
            fire_rating TEXT NOT NULL DEFAULT 'none'
                CHECK (fire_rating IN ('none', 'treated', 'certified')),
            storage_location TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (production_id, code)
        );
        CREATE INDEX idx_scenic_elements_production
            ON scenic_elements (production_id, status);
        CREATE INDEX idx_scenic_elements_workshop
            ON scenic_elements (workshop_id, status);

        CREATE TABLE scenic_tasks (
            id INTEGER PRIMARY KEY,
            element_id INTEGER NOT NULL REFERENCES scenic_elements (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('carpentry', 'metalwork', 'paint',
                                'finish', 'electrical', 'rigging',
                                'inspection')),
            title TEXT NOT NULL,
            assignee_person_id INTEGER REFERENCES people (id),
            planned_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (planned_minutes >= 0),
            actual_minutes INTEGER CHECK (actual_minutes IS NULL
                                          OR actual_minutes >= 0),
            due_on TEXT,
            completed_on TEXT,
            status TEXT NOT NULL DEFAULT 'todo'
                CHECK (status IN ('todo', 'in_progress', 'done',
                                  'blocked', 'cancelled')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_scenic_tasks_element
            ON scenic_tasks (element_id, status);
        CREATE INDEX idx_scenic_tasks_assignee
            ON scenic_tasks (assignee_person_id, status);

        CREATE TABLE scenic_costs (
            id INTEGER PRIMARY KEY,
            element_id INTEGER NOT NULL REFERENCES scenic_elements (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('materials', 'labour', 'hire',
                                'transport', 'other')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            spent_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_scenic_costs_element
            ON scenic_costs (element_id, spent_on);

        CREATE TABLE scenic_signoffs (
            id INTEGER PRIMARY KEY,
            element_id INTEGER NOT NULL REFERENCES scenic_elements (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('structural', 'fire', 'rigging',
                                'electrical')),
            signer_person_id INTEGER NOT NULL REFERENCES people (id),
            result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
            signed_on TEXT NOT NULL,
            expires_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (expires_on IS NULL OR expires_on >= signed_on)
        );
        CREATE INDEX idx_scenic_signoffs_element
            ON scenic_signoffs (element_id, kind, signed_on);

        CREATE TABLE scenic_moves (
            id INTEGER PRIMARY KEY,
            element_id INTEGER NOT NULL REFERENCES scenic_elements (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('fit_up', 'strike', 'transfer', 'store')),
            scheduled_at TEXT NOT NULL,
            completed_at TEXT,
            from_location TEXT NOT NULL DEFAULT '',
            to_location TEXT NOT NULL DEFAULT '',
            crew_size INTEGER NOT NULL DEFAULT 1
                CHECK (crew_size BETWEEN 1 AND 100),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'done', 'cancelled')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_scenic_moves_element
            ON scenic_moves (element_id, status, scheduled_at);
        """,
    ),
    (
        44,
        """
        CREATE TABLE diary_holds (
            id INTEGER PRIMARY KEY,
            stage_id INTEGER NOT NULL REFERENCES stages (id),
            production_id INTEGER REFERENCES productions (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('fit_up', 'tech', 'dress',
                                'performance_block', 'rehearsal_block',
                                'maintenance', 'dark', 'hire_block',
                                'other')),
            title TEXT NOT NULL DEFAULT '',
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pencilled'
                CHECK (status IN ('pencilled', 'held', 'confirmed',
                                  'released', 'cancelled', 'expired')),
            option_rank INTEGER NOT NULL DEFAULT 1
                CHECK (option_rank BETWEEN 1 AND 99),
            expires_at TEXT,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_at > starts_at),
            CHECK (kind NOT IN ('maintenance', 'dark')
                   OR production_id IS NULL),
            CHECK (kind IN ('maintenance', 'dark')
                   OR production_id IS NOT NULL)
        );
        CREATE INDEX idx_diary_holds_stage
            ON diary_holds (stage_id, status, starts_at);
        CREATE INDEX idx_diary_holds_production
            ON diary_holds (production_id, status);
        CREATE INDEX idx_diary_holds_expiry
            ON diary_holds (status, expires_at);
        """,
    ),
    (
        45,
        """
        CREATE TABLE fx_certificates (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL REFERENCES people (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('pyro', 'flame', 'firearms', 'laser',
                                'atmospheric')),
            certificate_number TEXT NOT NULL UNIQUE,
            issued_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            CHECK (expires_on > issued_on)
        );
        CREATE INDEX idx_fx_certificates_person
            ON fx_certificates (person_id, kind, expires_on);

        CREATE TABLE fx_stores (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            licence_limit_grams INTEGER NOT NULL
                CHECK (licence_limit_grams > 0),
            licence_reference TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'closed')),
            UNIQUE (venue_id, code)
        );
        CREATE INDEX idx_fx_stores_venue ON fx_stores (venue_id, status);

        CREATE TABLE fx_effects (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('pyrotechnic', 'flame', 'firearm_blank',
                                'haze', 'fog', 'confetti', 'co2_jet',
                                'laser', 'strobe')),
            status TEXT NOT NULL DEFAULT 'designed'
                CHECK (status IN ('designed', 'approved', 'installed',
                                  'retired')),
            cue_reference TEXT NOT NULL DEFAULT '',
            device_count INTEGER NOT NULL DEFAULT 1
                CHECK (device_count BETWEEN 1 AND 500),
            approver_person_id INTEGER REFERENCES people (id),
            approved_on TEXT,
            conditions TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (production_id, code)
        );
        CREATE INDEX idx_fx_effects_production
            ON fx_effects (production_id, status);

        CREATE TABLE fx_batches (
            id INTEGER PRIMARY KEY,
            effect_id INTEGER NOT NULL REFERENCES fx_effects (id),
            store_id INTEGER NOT NULL REFERENCES fx_stores (id),
            batch_code TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity >= 0),
            unit_grams INTEGER NOT NULL DEFAULT 0
                CHECK (unit_grams >= 0),
            received_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            CHECK (expires_on > received_on)
        );
        CREATE INDEX idx_fx_batches_effect
            ON fx_batches (effect_id, expires_on);
        CREATE INDEX idx_fx_batches_store ON fx_batches (store_id);

        CREATE TABLE fx_firings (
            id INTEGER PRIMARY KEY,
            effect_id INTEGER NOT NULL REFERENCES fx_effects (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            operator_person_id INTEGER NOT NULL REFERENCES people (id),
            batch_id INTEGER REFERENCES fx_batches (id),
            units_used INTEGER NOT NULL DEFAULT 0
                CHECK (units_used >= 0),
            outcome TEXT NOT NULL
                CHECK (outcome IN ('fired', 'misfire', 'aborted')),
            fired_at TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (effect_id, performance_id)
        );
        CREATE INDEX idx_fx_firings_effect
            ON fx_firings (effect_id, fired_at);
        CREATE INDEX idx_fx_firings_performance
            ON fx_firings (performance_id);

        CREATE TABLE fx_incidents (
            id INTEGER PRIMARY KEY,
            firing_id INTEGER NOT NULL REFERENCES fx_firings (id),
            severity TEXT NOT NULL DEFAULT 'high'
                CHECK (severity IN ('low', 'medium', 'high', 'critical')),
            description TEXT NOT NULL,
            reported_on TEXT NOT NULL,
            resolved_on TEXT,
            resolution TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_fx_incidents_firing
            ON fx_incidents (firing_id, resolved_on);
        """,
    ),
    (
        46,
        """
        CREATE TABLE sound_packs (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            serial TEXT NOT NULL UNIQUE,
            band TEXT NOT NULL
                CHECK (band IN ('uhf', 'vhf', 'dect', 'ism_2g4', 'ism_5g8')),
            freq_min_khz INTEGER NOT NULL CHECK (freq_min_khz > 0),
            freq_max_khz INTEGER NOT NULL CHECK (freq_max_khz > 0),
            hire_cents_per_week INTEGER NOT NULL DEFAULT 0
                CHECK (hire_cents_per_week >= 0),
            status TEXT NOT NULL DEFAULT 'available'
                CHECK (status IN ('available', 'maintenance', 'retired')),
            UNIQUE (venue_id, code),
            CHECK (freq_max_khz > freq_min_khz)
        );
        CREATE INDEX idx_sound_packs_venue ON sound_packs (venue_id, status);

        CREATE TABLE sound_channels (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            channel_number INTEGER NOT NULL
                CHECK (channel_number BETWEEN 1 AND 512),
            label TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('wireless_mic', 'wired_mic', 'playback',
                                'instrument', 'di', 'comms', 'spare')),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'patched', 'soundchecked',
                                  'live', 'failed', 'retired')),
            person_id INTEGER REFERENCES people (id),
            role_id INTEGER REFERENCES roles (id),
            pack_id INTEGER REFERENCES sound_packs (id),
            frequency_khz INTEGER CHECK (frequency_khz IS NULL
                                         OR frequency_khz > 0),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (production_id, code),
            CHECK ((kind = 'wireless_mic' AND pack_id IS NOT NULL
                    AND frequency_khz IS NOT NULL)
                   OR (kind != 'wireless_mic' AND pack_id IS NULL
                       AND frequency_khz IS NULL))
        );
        CREATE INDEX idx_sound_channels_production
            ON sound_channels (production_id, status, channel_number);
        CREATE INDEX idx_sound_channels_pack
            ON sound_channels (pack_id, status);
        CREATE INDEX idx_sound_channels_person
            ON sound_channels (production_id, person_id, status);

        CREATE TABLE sound_checks (
            id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL REFERENCES sound_channels (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            checked_by_person_id INTEGER NOT NULL REFERENCES people (id),
            checked_at TEXT NOT NULL,
            result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
            battery_percent INTEGER
                CHECK (battery_percent IS NULL
                       OR battery_percent BETWEEN 0 AND 100),
            rf_dbm INTEGER CHECK (rf_dbm IS NULL
                                  OR rf_dbm BETWEEN -140 AND 0),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_sound_checks_channel
            ON sound_checks (channel_id, performance_id, checked_at);
        CREATE INDEX idx_sound_checks_performance
            ON sound_checks (performance_id, result);

        CREATE TABLE sound_handoffs (
            id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL REFERENCES sound_channels (id),
            from_person_id INTEGER NOT NULL REFERENCES people (id),
            to_person_id INTEGER NOT NULL REFERENCES people (id),
            show_minute INTEGER NOT NULL CHECK (show_minute >= 0),
            cue_reference TEXT NOT NULL DEFAULT '',
            quick_change_seconds INTEGER NOT NULL DEFAULT 0
                CHECK (quick_change_seconds >= 0),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'done', 'cancelled')),
            CHECK (from_person_id != to_person_id)
        );
        CREATE INDEX idx_sound_handoffs_channel
            ON sound_handoffs (channel_id, status, show_minute);

        CREATE TABLE sound_faults (
            id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL REFERENCES sound_channels (id),
            performance_id INTEGER REFERENCES performances (id),
            severity TEXT NOT NULL DEFAULT 'medium'
                CHECK (severity IN ('low', 'medium', 'high', 'critical')),
            description TEXT NOT NULL,
            reported_at TEXT NOT NULL,
            resolved_at TEXT,
            resolution TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_sound_faults_channel
            ON sound_faults (channel_id, resolved_at);
        """,
    ),
    (
        47,
        """
        CREATE TABLE projection_surfaces (
            id INTEGER PRIMARY KEY,
            stage_id INTEGER NOT NULL REFERENCES stages (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('cyclorama', 'gauze', 'screen', 'scenic_flat',
                                'floor', 'ceiling', 'led_wall')),
            width_cm INTEGER NOT NULL CHECK (width_cm > 0),
            height_cm INTEGER NOT NULL CHECK (height_cm > 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'retired')),
            UNIQUE (stage_id, code)
        );
        CREATE INDEX idx_projection_surfaces_stage
            ON projection_surfaces (stage_id, status);

        CREATE TABLE projection_servers (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            output_capacity INTEGER NOT NULL
                CHECK (output_capacity BETWEEN 1 AND 64),
            hire_cents_per_week INTEGER NOT NULL DEFAULT 0
                CHECK (hire_cents_per_week >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'retired')),
            UNIQUE (venue_id, code)
        );
        CREATE INDEX idx_projection_servers_venue
            ON projection_servers (venue_id, status);

        CREATE TABLE projection_assets (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            title TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('still', 'video', 'animation', 'live_feed',
                                'text', 'test_pattern')),
            version INTEGER NOT NULL CHECK (version >= 1),
            checksum TEXT NOT NULL,
            width_px INTEGER NOT NULL CHECK (width_px > 0),
            height_px INTEGER NOT NULL CHECK (height_px > 0),
            duration_seconds INTEGER NOT NULL DEFAULT 0
                CHECK (duration_seconds >= 0),
            rights_from TEXT NOT NULL,
            rights_until TEXT NOT NULL,
            licence_cents INTEGER NOT NULL DEFAULT 0
                CHECK (licence_cents >= 0),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved', 'superseded',
                                  'withdrawn')),
            approver_person_id INTEGER REFERENCES people (id),
            approved_on TEXT,
            UNIQUE (production_id, code, version),
            CHECK (rights_until >= rights_from)
        );
        CREATE INDEX idx_projection_assets_production
            ON projection_assets (production_id, code, version);

        CREATE TABLE projection_outputs (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            surface_id INTEGER NOT NULL REFERENCES projection_surfaces (id),
            server_id INTEGER NOT NULL REFERENCES projection_servers (id),
            output_number INTEGER NOT NULL
                CHECK (output_number BETWEEN 1 AND 64),
            projector_lumens INTEGER NOT NULL CHECK (projector_lumens > 0),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'aligned', 'live', 'failed',
                                  'retired')),
            UNIQUE (production_id, code)
        );
        CREATE INDEX idx_projection_outputs_production
            ON projection_outputs (production_id, status);
        CREATE INDEX idx_projection_outputs_server
            ON projection_outputs (server_id, output_number, status);
        CREATE INDEX idx_projection_outputs_surface
            ON projection_outputs (surface_id, status);

        CREATE TABLE projection_cues (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            output_id INTEGER NOT NULL REFERENCES projection_outputs (id),
            asset_id INTEGER NOT NULL REFERENCES projection_assets (id),
            start_second INTEGER NOT NULL CHECK (start_second >= 0),
            duration_seconds INTEGER NOT NULL CHECK (duration_seconds > 0),
            fade_seconds INTEGER NOT NULL DEFAULT 0
                CHECK (fade_seconds >= 0),
            layer INTEGER NOT NULL DEFAULT 1 CHECK (layer BETWEEN 1 AND 4),
            cue_reference TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'locked', 'cancelled')),
            UNIQUE (production_id, code)
        );
        CREATE INDEX idx_projection_cues_output
            ON projection_cues (output_id, status, start_second);
        CREATE INDEX idx_projection_cues_asset
            ON projection_cues (asset_id, status);

        CREATE TABLE projection_calibrations (
            id INTEGER PRIMARY KEY,
            output_id INTEGER NOT NULL REFERENCES projection_outputs (id),
            calibrated_by_person_id INTEGER NOT NULL REFERENCES people (id),
            calibrated_at TEXT NOT NULL,
            result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
            brightness_percent INTEGER NOT NULL
                CHECK (brightness_percent BETWEEN 0 AND 100),
            focus_percent INTEGER NOT NULL
                CHECK (focus_percent BETWEEN 0 AND 100),
            alignment_percent INTEGER NOT NULL
                CHECK (alignment_percent BETWEEN 0 AND 100),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_projection_calibrations_output
            ON projection_calibrations (output_id, calibrated_at);

        CREATE TABLE projection_faults (
            id INTEGER PRIMARY KEY,
            output_id INTEGER NOT NULL REFERENCES projection_outputs (id),
            performance_id INTEGER REFERENCES performances (id),
            severity TEXT NOT NULL DEFAULT 'medium'
                CHECK (severity IN ('low', 'medium', 'high', 'critical')),
            description TEXT NOT NULL,
            reported_at TEXT NOT NULL,
            resolved_at TEXT,
            resolution TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_projection_faults_output
            ON projection_faults (output_id, resolved_at);

        CREATE TABLE projection_show_log (
            id INTEGER PRIMARY KEY,
            cue_id INTEGER NOT NULL REFERENCES projection_cues (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            outcome TEXT NOT NULL
                CHECK (outcome IN ('executed', 'skipped', 'failed')),
            executed_at TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (cue_id, performance_id)
        );
        CREATE INDEX idx_projection_show_log_cue
            ON projection_show_log (cue_id, executed_at);
        CREATE INDEX idx_projection_show_log_performance
            ON projection_show_log (performance_id);
        """,
    ),
    (
        48,
        """
        CREATE TABLE health_practitioners (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('physio', 'osteopath', 'vocal_coach',
                                'doctor', 'psychologist', 'massage')),
            email TEXT NOT NULL,
            session_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (session_fee_cents >= 0),
            session_minutes INTEGER NOT NULL DEFAULT 45
                CHECK (session_minutes BETWEEN 5 AND 480),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive'))
        );

        CREATE TABLE health_episodes (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL REFERENCES people (id),
            production_id INTEGER REFERENCES productions (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('injury', 'illness', 'vocal',
                                'mental_health', 'other')),
            body_area TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL,
            fitness TEXT NOT NULL DEFAULT 'modified'
                CHECK (fitness IN ('fit', 'modified', 'unfit')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'under_treatment',
                                  'cleared', 'closed')),
            started_on TEXT NOT NULL,
            expected_return_on TEXT,
            cleared_on TEXT,
            clearance_note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_health_episodes_person
            ON health_episodes (person_id, status);
        CREATE INDEX idx_health_episodes_production
            ON health_episodes (production_id);

        CREATE TABLE health_appointments (
            id INTEGER PRIMARY KEY,
            practitioner_id INTEGER NOT NULL
                REFERENCES health_practitioners (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            episode_id INTEGER REFERENCES health_episodes (id),
            starts_at TEXT NOT NULL,
            minutes INTEGER NOT NULL CHECK (minutes BETWEEN 5 AND 480),
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            charge_cents INTEGER NOT NULL DEFAULT 0
                CHECK (charge_cents >= 0),
            status TEXT NOT NULL DEFAULT 'booked'
                CHECK (status IN ('booked', 'attended',
                                  'no_show', 'cancelled')),
            invoiced_on TEXT,
            invoice_reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_health_appointments_practitioner
            ON health_appointments (practitioner_id, starts_at);
        CREATE INDEX idx_health_appointments_person
            ON health_appointments (person_id, starts_at);
        CREATE INDEX idx_health_appointments_episode
            ON health_appointments (episode_id);

        CREATE TABLE health_payments (
            id INTEGER PRIMARY KEY,
            appointment_id INTEGER NOT NULL
                REFERENCES health_appointments (id),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            paid_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_health_payments_appointment
            ON health_payments (appointment_id);
        """,
    ),
    (
        49,
        """
        CREATE TABLE automation_axes (
            id INTEGER PRIMARY KEY,
            stage_id INTEGER NOT NULL REFERENCES stages (id),
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('revolve', 'lift', 'wagon', 'flying_bar',
                                'trap', 'turntable', 'other')),
            unit TEXT NOT NULL DEFAULT 'mm'
                CHECK (unit IN ('mm', 'degrees')),
            min_position INTEGER NOT NULL,
            max_position INTEGER NOT NULL,
            home_position INTEGER NOT NULL,
            max_speed INTEGER NOT NULL
                CHECK (max_speed BETWEEN 1 AND 10000),
            load_capacity_grams INTEGER NOT NULL
                CHECK (load_capacity_grams BETWEEN 1 AND 100000000),
            service_interval_days INTEGER NOT NULL DEFAULT 180
                CHECK (service_interval_days BETWEEN 7 AND 3650),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'retired')),
            CHECK (max_position > min_position),
            CHECK (home_position BETWEEN min_position AND max_position)
        );
        CREATE INDEX idx_automation_axes_stage
            ON automation_axes (stage_id, status);

        CREATE TABLE automation_inspections (
            id INTEGER PRIMARY KEY,
            axis_id INTEGER NOT NULL REFERENCES automation_axes (id),
            inspector_id INTEGER NOT NULL REFERENCES people (id),
            inspected_on TEXT NOT NULL,
            result TEXT NOT NULL
                CHECK (result IN ('pass', 'advisory', 'fail')),
            expires_on TEXT,
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_automation_inspections_axis
            ON automation_inspections (axis_id, inspected_on, id);

        CREATE TABLE automation_certifications (
            id INTEGER PRIMARY KEY,
            axis_id INTEGER NOT NULL REFERENCES automation_axes (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            level TEXT NOT NULL DEFAULT 'operator'
                CHECK (level IN ('operator', 'supervisor')),
            certified_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            revoked_on TEXT,
            CHECK (expires_on > certified_on)
        );
        CREATE INDEX idx_automation_certifications_axis
            ON automation_certifications (axis_id, person_id);
        CREATE INDEX idx_automation_certifications_person
            ON automation_certifications (person_id, expires_on);

        CREATE TABLE automation_moves (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            axis_id INTEGER NOT NULL REFERENCES automation_axes (id),
            operator_id INTEGER REFERENCES people (id),
            cue_label TEXT NOT NULL,
            cue_seconds INTEGER NOT NULL
                CHECK (cue_seconds BETWEEN 0 AND 86400),
            from_position INTEGER NOT NULL,
            to_position INTEGER NOT NULL,
            duration_seconds INTEGER NOT NULL
                CHECK (duration_seconds BETWEEN 1 AND 3600),
            load_grams INTEGER NOT NULL DEFAULT 0
                CHECK (load_grams >= 0),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'plotted', 'approved', 'cut')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (from_position <> to_position)
        );
        CREATE INDEX idx_automation_moves_production
            ON automation_moves (production_id, cue_seconds, id);
        CREATE INDEX idx_automation_moves_axis
            ON automation_moves (axis_id, production_id, status);

        CREATE TABLE automation_executions (
            id INTEGER PRIMARY KEY,
            move_id INTEGER NOT NULL REFERENCES automation_moves (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            operator_id INTEGER NOT NULL REFERENCES people (id),
            executed_at TEXT NOT NULL,
            outcome TEXT NOT NULL
                CHECK (outcome IN ('completed', 'faulted', 'aborted',
                                   'skipped')),
            actual_duration_seconds INTEGER
                CHECK (actual_duration_seconds IS NULL
                       OR actual_duration_seconds BETWEEN 1 AND 3600),
            repair_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (repair_cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (move_id, performance_id)
        );
        CREATE INDEX idx_automation_executions_performance
            ON automation_executions (performance_id, executed_at);
        CREATE INDEX idx_automation_executions_move
            ON automation_executions (move_id, outcome);
        """,
    ),
    (
        50,
        """
        CREATE TABLE sustainability_factors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            source_kind TEXT NOT NULL
                CHECK (source_kind IN ('grid_electricity', 'natural_gas',
                                       'diesel', 'petrol', 'flight', 'rail',
                                       'freight', 'waste_landfill',
                                       'waste_recycling', 'waste_compost',
                                       'waste_reuse', 'materials', 'water',
                                       'other')),
            unit TEXT NOT NULL
                CHECK (unit IN ('kwh', 'litre', 'passenger_km', 'tonne_km',
                                'kg', 'cubic_metre', 'item')),
            grams_per_unit INTEGER NOT NULL
                CHECK (grams_per_unit BETWEEN 0 AND 100000000),
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            source TEXT NOT NULL DEFAULT '',
            CHECK (effective_to IS NULL OR effective_to >= effective_from)
        );
        CREATE INDEX idx_sustainability_factors_lookup
            ON sustainability_factors (source_kind, unit, effective_from);

        CREATE TABLE sustainability_meters (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL UNIQUE,
            utility TEXT NOT NULL
                CHECK (utility IN ('electricity', 'gas', 'water', 'diesel')),
            unit TEXT NOT NULL
                CHECK (unit IN ('kwh', 'litre', 'cubic_metre')),
            serial TEXT NOT NULL DEFAULT '',
            installed_on TEXT NOT NULL,
            rollover_at INTEGER
                CHECK (rollover_at IS NULL
                       OR rollover_at BETWEEN 10 AND 1000000000),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            retired_on TEXT,
            CHECK (retired_on IS NULL OR retired_on >= installed_on)
        );
        CREATE INDEX idx_sustainability_meters_venue
            ON sustainability_meters (venue_id, status);

        CREATE TABLE sustainability_meter_readings (
            id INTEGER PRIMARY KEY,
            meter_id INTEGER NOT NULL REFERENCES sustainability_meters (id),
            factor_id INTEGER REFERENCES sustainability_factors (id),
            read_on TEXT NOT NULL,
            reading_value INTEGER NOT NULL CHECK (reading_value >= 0),
            kind TEXT NOT NULL DEFAULT 'actual'
                CHECK (kind IN ('actual', 'estimated')),
            consumption_units INTEGER
                CHECK (consumption_units IS NULL OR consumption_units >= 0),
            period_days INTEGER
                CHECK (period_days IS NULL OR period_days >= 1),
            grams_co2e INTEGER
                CHECK (grams_co2e IS NULL OR grams_co2e >= 0),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (meter_id, read_on)
        );
        CREATE INDEX idx_sustainability_readings_meter
            ON sustainability_meter_readings (meter_id, read_on, id);

        CREATE TABLE sustainability_activities (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            factor_id INTEGER NOT NULL REFERENCES sustainability_factors (id),
            category TEXT NOT NULL
                CHECK (category IN ('energy', 'travel', 'freight',
                                    'materials', 'waste', 'water', 'other')),
            source_kind TEXT NOT NULL,
            occurred_on TEXT NOT NULL,
            description TEXT NOT NULL,
            quantity_milliunits INTEGER NOT NULL
                CHECK (quantity_milliunits BETWEEN 1 AND 1000000000000),
            grams_co2e INTEGER NOT NULL CHECK (grams_co2e >= 0),
            status TEXT NOT NULL DEFAULT 'recorded'
                CHECK (status IN ('recorded', 'void')),
            voided_on TEXT,
            void_reason TEXT NOT NULL DEFAULT '',
            CHECK (voided_on IS NULL OR voided_on >= occurred_on)
        );
        CREATE INDEX idx_sustainability_activities_production
            ON sustainability_activities (production_id, status, category);
        CREATE INDEX idx_sustainability_activities_date
            ON sustainability_activities (occurred_on, source_kind);

        CREATE TABLE sustainability_budgets (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL UNIQUE
                REFERENCES productions (id),
            budget_grams INTEGER NOT NULL
                CHECK (budget_grams BETWEEN 1 AND 1000000000000),
            alert_threshold_bp INTEGER NOT NULL DEFAULT 8000
                CHECK (alert_threshold_bp BETWEEN 1 AND 10000),
            revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
            notes TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE sustainability_initiatives (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('energy', 'travel', 'freight',
                                    'materials', 'waste', 'water', 'other')),
            production_id INTEGER REFERENCES productions (id),
            venue_id INTEGER REFERENCES venues (id),
            owner_id INTEGER REFERENCES people (id),
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'approved', 'in_progress',
                                  'completed', 'rejected', 'abandoned')),
            estimated_saving_grams INTEGER NOT NULL DEFAULT 0
                CHECK (estimated_saving_grams >= 0),
            verified_saving_grams INTEGER
                CHECK (verified_saving_grams IS NULL
                       OR verified_saving_grams >= 0),
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            proposed_on TEXT NOT NULL,
            started_on TEXT,
            completed_on TEXT,
            closed_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            CHECK (started_on IS NULL OR started_on >= proposed_on),
            CHECK (completed_on IS NULL
                   OR (started_on IS NOT NULL AND completed_on >= started_on)),
            CHECK (closed_on IS NULL OR closed_on >= proposed_on)
        );
        CREATE INDEX idx_sustainability_initiatives_status
            ON sustainability_initiatives (status, category);

        CREATE TABLE sustainability_offsets (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            provider TEXT NOT NULL,
            project TEXT NOT NULL,
            vintage_year INTEGER NOT NULL
                CHECK (vintage_year BETWEEN 1990 AND 2100),
            grams_purchased INTEGER NOT NULL
                CHECK (grams_purchased BETWEEN 1 AND 1000000000000),
            price_cents INTEGER NOT NULL DEFAULT 0 CHECK (price_cents >= 0),
            purchased_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE sustainability_offset_retirements (
            id INTEGER PRIMARY KEY,
            offset_id INTEGER NOT NULL REFERENCES sustainability_offsets (id),
            production_id INTEGER REFERENCES productions (id),
            season_id INTEGER REFERENCES seasons (id),
            grams INTEGER NOT NULL CHECK (grams >= 1),
            retired_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            CHECK ((production_id IS NULL) <> (season_id IS NULL))
        );
        CREATE INDEX idx_sustainability_retirements_offset
            ON sustainability_offset_retirements (offset_id, retired_on);
        CREATE INDEX idx_sustainability_retirements_production
            ON sustainability_offset_retirements (production_id, retired_on);
        CREATE INDEX idx_sustainability_retirements_season
            ON sustainability_offset_retirements (season_id, retired_on);
        """,
    ),
    (
        51,
        """
        CREATE TABLE archive_locations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            venue_id INTEGER REFERENCES venues (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('store', 'strongroom', 'offsite',
                                'display', 'reading_room')),
            capacity_items INTEGER NOT NULL
                CHECK (capacity_items BETWEEN 1 AND 100000),
            climate_controlled INTEGER NOT NULL DEFAULT 0
                CHECK (climate_controlled IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'closed')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_archive_locations_venue
            ON archive_locations (venue_id, status);

        CREATE TABLE archive_items (
            id INTEGER PRIMARY KEY,
            accession_number TEXT NOT NULL UNIQUE,
            accession_year INTEGER NOT NULL
                CHECK (accession_year BETWEEN 1900 AND 2100),
            accession_seq INTEGER NOT NULL CHECK (accession_seq >= 1),
            title TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('prompt_book', 'design',
                                'costume_of_record', 'recording',
                                'poster', 'programme', 'photograph',
                                'correspondence', 'model',
                                'prop_of_record', 'manuscript', 'other')),
            production_id INTEGER REFERENCES productions (id),
            season_id INTEGER REFERENCES seasons (id),
            venue_id INTEGER REFERENCES venues (id),
            location_id INTEGER REFERENCES archive_locations (id),
            source_kind TEXT NOT NULL DEFAULT 'company_creation'
                CHECK (source_kind IN ('donation', 'purchase', 'transfer',
                                       'bequest', 'company_creation',
                                       'unknown')),
            provenance TEXT NOT NULL DEFAULT '',
            donor_name TEXT NOT NULL DEFAULT '',
            acquired_on TEXT NOT NULL,
            condition_grade TEXT NOT NULL DEFAULT 'good'
                CHECK (condition_grade IN ('excellent', 'good', 'fair',
                                           'poor', 'fragile')),
            status TEXT NOT NULL DEFAULT 'held'
                CHECK (status IN ('held', 'on_loan', 'in_conservation',
                                  'deaccession_pending', 'deaccessioned')),
            access_level TEXT NOT NULL DEFAULT 'open'
                CHECK (access_level IN ('open', 'restricted', 'closed')),
            appraisal_cents INTEGER NOT NULL DEFAULT 0
                CHECK (appraisal_cents >= 0),
            insurance_cents INTEGER NOT NULL DEFAULT 0
                CHECK (insurance_cents >= 0),
            appraised_on TEXT,
            appraiser TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            CHECK (appraised_on IS NULL OR appraised_on >= acquired_on),
            UNIQUE (accession_year, accession_seq)
        );
        CREATE INDEX idx_archive_items_kind
            ON archive_items (kind, status);
        CREATE INDEX idx_archive_items_production
            ON archive_items (production_id, status);
        CREATE INDEX idx_archive_items_season
            ON archive_items (season_id, status);
        CREATE INDEX idx_archive_items_location
            ON archive_items (location_id, status);
        CREATE INDEX idx_archive_items_condition
            ON archive_items (condition_grade, status);

        CREATE TABLE archive_appraisals (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES archive_items (id),
            appraised_on TEXT NOT NULL,
            appraiser TEXT NOT NULL,
            value_cents INTEGER NOT NULL CHECK (value_cents >= 0),
            insurance_cents INTEGER NOT NULL CHECK (insurance_cents >= 0),
            method TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_archive_appraisals_item
            ON archive_appraisals (item_id, appraised_on, id);

        CREATE TABLE archive_condition_checks (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES archive_items (id),
            checked_on TEXT NOT NULL,
            condition_grade TEXT NOT NULL
                CHECK (condition_grade IN ('excellent', 'good', 'fair',
                                           'poor', 'fragile')),
            checker TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_archive_condition_checks_item
            ON archive_condition_checks (item_id, checked_on, id);

        CREATE TABLE archive_conservation (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES archive_items (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('cleaning', 'repair', 'remounting',
                                'stabilisation', 'restoration', 'framing',
                                'pest_treatment', 'other')),
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'approved', 'in_progress',
                                  'completed', 'cancelled')),
            conservator TEXT NOT NULL DEFAULT '',
            estimated_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (estimated_cost_cents >= 0),
            actual_cost_cents INTEGER
                CHECK (actual_cost_cents IS NULL OR actual_cost_cents >= 0),
            condition_before TEXT NOT NULL
                CHECK (condition_before IN ('excellent', 'good', 'fair',
                                            'poor', 'fragile')),
            condition_after TEXT
                CHECK (condition_after IS NULL
                       OR condition_after IN ('excellent', 'good', 'fair',
                                              'poor', 'fragile')),
            proposed_on TEXT NOT NULL,
            started_on TEXT,
            completed_on TEXT,
            closed_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (started_on IS NULL OR started_on >= proposed_on),
            CHECK (completed_on IS NULL
                   OR (started_on IS NOT NULL
                       AND completed_on >= started_on)),
            CHECK (closed_on IS NULL OR closed_on >= proposed_on)
        );
        CREATE INDEX idx_archive_conservation_item
            ON archive_conservation (item_id, status);
        CREATE INDEX idx_archive_conservation_status
            ON archive_conservation (status, proposed_on);

        CREATE TABLE archive_loans (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES archive_items (id),
            borrower TEXT NOT NULL,
            contact_name TEXT NOT NULL DEFAULT '',
            contact_email TEXT NOT NULL DEFAULT '',
            purpose TEXT NOT NULL
                CHECK (purpose IN ('exhibition', 'research', 'display',
                                   'touring', 'other')),
            status TEXT NOT NULL DEFAULT 'requested'
                CHECK (status IN ('requested', 'approved', 'out',
                                  'returned', 'rejected', 'cancelled')),
            requested_on TEXT NOT NULL,
            planned_out_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            out_on TEXT,
            returned_on TEXT,
            insurance_cents INTEGER NOT NULL DEFAULT 0
                CHECK (insurance_cents >= 0),
            insurance_reference TEXT NOT NULL DEFAULT '',
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            condition_out TEXT
                CHECK (condition_out IS NULL
                       OR condition_out IN ('excellent', 'good', 'fair',
                                            'poor', 'fragile')),
            condition_in TEXT
                CHECK (condition_in IS NULL
                       OR condition_in IN ('excellent', 'good', 'fair',
                                           'poor', 'fragile')),
            damage_notes TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (planned_out_on >= requested_on),
            CHECK (due_on >= planned_out_on),
            CHECK (out_on IS NULL OR out_on >= requested_on),
            CHECK (returned_on IS NULL
                   OR (out_on IS NOT NULL AND returned_on >= out_on))
        );
        CREATE INDEX idx_archive_loans_item
            ON archive_loans (item_id, status, planned_out_on);
        CREATE INDEX idx_archive_loans_due
            ON archive_loans (status, due_on);

        CREATE TABLE archive_digitisation (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES archive_items (id),
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'in_progress', 'completed',
                                  'failed', 'cancelled')),
            format TEXT NOT NULL
                CHECK (format IN ('pdf', 'tiff', 'jpeg', 'wav', 'mp4',
                                  'other')),
            priority INTEGER NOT NULL DEFAULT 3
                CHECK (priority BETWEEN 1 AND 5),
            queued_on TEXT NOT NULL,
            started_on TEXT,
            completed_on TEXT,
            operator TEXT NOT NULL DEFAULT '',
            file_uri TEXT NOT NULL DEFAULT '',
            checksum_sha256 TEXT NOT NULL DEFAULT '',
            file_bytes INTEGER
                CHECK (file_bytes IS NULL OR file_bytes >= 1),
            pages INTEGER CHECK (pages IS NULL OR pages >= 1),
            failure_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (started_on IS NULL OR started_on >= queued_on),
            CHECK (completed_on IS NULL OR completed_on >= queued_on)
        );
        CREATE INDEX idx_archive_digitisation_item
            ON archive_digitisation (item_id, status);
        CREATE INDEX idx_archive_digitisation_status
            ON archive_digitisation (status, priority, queued_on);

        CREATE TABLE archive_access_requests (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES archive_items (id),
            researcher_name TEXT NOT NULL,
            researcher_email TEXT NOT NULL,
            institution TEXT NOT NULL DEFAULT '',
            purpose TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'requested'
                CHECK (status IN ('requested', 'approved', 'denied',
                                  'completed', 'cancelled', 'no_show')),
            requested_on TEXT NOT NULL,
            visit_on TEXT NOT NULL,
            supervised INTEGER NOT NULL DEFAULT 0
                CHECK (supervised IN (0, 1)),
            decision_note TEXT NOT NULL DEFAULT '',
            completed_on TEXT,
            CHECK (visit_on >= requested_on),
            CHECK (completed_on IS NULL OR completed_on >= visit_on)
        );
        CREATE INDEX idx_archive_access_item
            ON archive_access_requests (item_id, status, visit_on);
        CREATE INDEX idx_archive_access_visit
            ON archive_access_requests (visit_on, status);

        CREATE TABLE archive_deaccessions (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES archive_items (id),
            reason_kind TEXT NOT NULL
                CHECK (reason_kind IN ('duplicate', 'out_of_scope',
                                       'deteriorated', 'lost', 'stolen',
                                       'transfer', 'other')),
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'approved', 'rejected',
                                  'completed')),
            proposed_by TEXT NOT NULL,
            proposed_on TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT,
            completed_on TEXT,
            method TEXT
                CHECK (method IS NULL
                       OR method IN ('transfer', 'sale', 'destruction',
                                     'return_to_donor', 'disposal')),
            recipient TEXT NOT NULL DEFAULT '',
            proceeds_cents INTEGER NOT NULL DEFAULT 0
                CHECK (proceeds_cents >= 0),
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (decided_on IS NULL OR decided_on >= proposed_on),
            CHECK (completed_on IS NULL
                   OR (decided_on IS NOT NULL
                       AND completed_on >= decided_on))
        );
        CREATE INDEX idx_archive_deaccessions_item
            ON archive_deaccessions (item_id, status);
        CREATE INDEX idx_archive_deaccessions_status
            ON archive_deaccessions (status, proposed_on);
        """,
    ),
    (
        52,
        """
        CREATE TABLE licensing_licences (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('premises', 'entertainment', 'alcohol',
                                'late_night', 'pyrotechnics',
                                'child_performance', 'food_hygiene',
                                'music', 'other')),
            authority TEXT NOT NULL,
            licence_number TEXT NOT NULL DEFAULT '',
            holder_name TEXT NOT NULL,
            responsible_person TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'applied'
                CHECK (status IN ('applied', 'active', 'suspended',
                                  'refused', 'surrendered', 'revoked')),
            applied_on TEXT NOT NULL,
            granted_on TEXT,
            current_term_starts_on TEXT,
            expires_on TEXT,
            capacity_limit INTEGER
                CHECK (capacity_limit IS NULL
                       OR capacity_limit BETWEEN 1 AND 100000),
            opens_at TEXT,
            closes_at TEXT,
            closes_next_day INTEGER NOT NULL DEFAULT 0
                CHECK (closes_next_day IN (0, 1)),
            fee_due_cents INTEGER NOT NULL DEFAULT 0
                CHECK (fee_due_cents >= 0),
            status_note TEXT NOT NULL DEFAULT '',
            status_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (granted_on IS NULL OR granted_on >= applied_on),
            CHECK (expires_on IS NULL
                   OR (granted_on IS NOT NULL AND expires_on >= granted_on)),
            CHECK (current_term_starts_on IS NULL
                   OR (granted_on IS NOT NULL
                       AND current_term_starts_on >= granted_on
                       AND expires_on IS NOT NULL
                       AND current_term_starts_on <= expires_on)),
            CHECK (status_on IS NULL OR status_on >= applied_on),
            CHECK ((opens_at IS NULL) = (closes_at IS NULL))
        );
        CREATE UNIQUE INDEX idx_licensing_licences_number
            ON licensing_licences (authority, licence_number)
            WHERE licence_number <> '';
        CREATE INDEX idx_licensing_licences_venue
            ON licensing_licences (venue_id, kind, status);
        CREATE INDEX idx_licensing_licences_expiry
            ON licensing_licences (status, expires_on);

        CREATE TABLE licensing_conditions (
            id INTEGER PRIMARY KEY,
            licence_id INTEGER NOT NULL REFERENCES licensing_licences (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('capacity', 'hours', 'noise', 'age',
                                'safety', 'record_keeping', 'staffing',
                                'other')),
            title TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'met', 'waived', 'breached')),
            due_on TEXT,
            evidence TEXT NOT NULL DEFAULT '',
            met_on TEXT,
            decided_on TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'met' OR met_on IS NOT NULL),
            CHECK (status <> 'waived' OR decided_on IS NOT NULL)
        );
        CREATE INDEX idx_licensing_conditions_licence
            ON licensing_conditions (licence_id, status, due_on);
        CREATE INDEX idx_licensing_conditions_due
            ON licensing_conditions (status, due_on);

        CREATE TABLE licensing_renewals (
            id INTEGER PRIMARY KEY,
            licence_id INTEGER NOT NULL REFERENCES licensing_licences (id),
            status TEXT NOT NULL DEFAULT 'applied'
                CHECK (status IN ('applied', 'approved', 'refused',
                                  'withdrawn')),
            applied_on TEXT NOT NULL,
            term_starts_on TEXT NOT NULL,
            term_expires_on TEXT NOT NULL,
            fee_due_cents INTEGER NOT NULL CHECK (fee_due_cents >= 1),
            new_licence_number TEXT NOT NULL DEFAULT '',
            gap_from_on TEXT,
            decided_on TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (term_expires_on >= term_starts_on),
            CHECK (decided_on IS NULL OR decided_on >= applied_on),
            CHECK (gap_from_on IS NULL OR gap_from_on <= term_starts_on)
        );
        CREATE INDEX idx_licensing_renewals_licence
            ON licensing_renewals (licence_id, status, term_starts_on);

        CREATE TABLE licensing_variations (
            id INTEGER PRIMARY KEY,
            licence_id INTEGER NOT NULL REFERENCES licensing_licences (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('capacity', 'hours', 'holder',
                                'conditions', 'other')),
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'applied'
                CHECK (status IN ('applied', 'approved', 'refused',
                                  'withdrawn')),
            applied_on TEXT NOT NULL,
            effective_on TEXT NOT NULL,
            fee_due_cents INTEGER NOT NULL DEFAULT 0
                CHECK (fee_due_cents >= 0),
            proposed_capacity INTEGER
                CHECK (proposed_capacity IS NULL
                       OR proposed_capacity BETWEEN 1 AND 100000),
            proposed_opens_at TEXT,
            proposed_closes_at TEXT,
            proposed_closes_next_day INTEGER NOT NULL DEFAULT 0
                CHECK (proposed_closes_next_day IN (0, 1)),
            proposed_holder TEXT NOT NULL DEFAULT '',
            decided_on TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (effective_on >= applied_on),
            CHECK (decided_on IS NULL OR decided_on >= applied_on),
            CHECK ((proposed_opens_at IS NULL)
                   = (proposed_closes_at IS NULL))
        );
        CREATE INDEX idx_licensing_variations_licence
            ON licensing_variations (licence_id, status, effective_on);

        CREATE TABLE licensing_inspections (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            licence_id INTEGER REFERENCES licensing_licences (id),
            authority TEXT NOT NULL,
            inspector TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('routine', 'complaint', 'renewal',
                                'incident', 'follow_up')),
            outcome TEXT NOT NULL
                CHECK (outcome IN ('satisfactory', 'minor_issues',
                                   'major_issues',
                                   'prohibition_recommended')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            visited_on TEXT NOT NULL,
            summary TEXT NOT NULL DEFAULT '',
            closed_on TEXT,
            CHECK (closed_on IS NULL OR closed_on >= visited_on)
        );
        CREATE INDEX idx_licensing_inspections_venue
            ON licensing_inspections (venue_id, visited_on, id);
        CREATE INDEX idx_licensing_inspections_licence
            ON licensing_inspections (licence_id, status);

        CREATE TABLE licensing_inspection_actions (
            id INTEGER PRIMARY KEY,
            inspection_id INTEGER NOT NULL
                REFERENCES licensing_inspections (id),
            title TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            severity TEXT NOT NULL
                CHECK (severity IN ('low', 'medium', 'high', 'critical')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'completed', 'waived')),
            due_on TEXT NOT NULL,
            completed_on TEXT,
            evidence TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_licensing_actions_inspection
            ON licensing_inspection_actions (inspection_id, status, due_on);
        CREATE INDEX idx_licensing_actions_due
            ON licensing_inspection_actions (status, severity, due_on);

        CREATE TABLE licensing_notices (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            licence_id INTEGER REFERENCES licensing_licences (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('improvement', 'prohibition')),
            authority TEXT NOT NULL,
            reference TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'in_force'
                CHECK (status IN ('in_force', 'under_appeal', 'lifted',
                                  'withdrawn')),
            issued_on TEXT NOT NULL,
            effective_on TEXT NOT NULL,
            compliance_due_on TEXT,
            grounds TEXT NOT NULL,
            required_action TEXT NOT NULL DEFAULT '',
            lifted_on TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (effective_on >= issued_on),
            CHECK (compliance_due_on IS NULL
                   OR compliance_due_on >= effective_on),
            CHECK (lifted_on IS NULL OR lifted_on >= effective_on)
        );
        CREATE INDEX idx_licensing_notices_venue
            ON licensing_notices (venue_id, status, effective_on);
        CREATE INDEX idx_licensing_notices_licence
            ON licensing_notices (licence_id, status);

        CREATE TABLE licensing_fee_payments (
            id INTEGER PRIMARY KEY,
            licence_id INTEGER NOT NULL REFERENCES licensing_licences (id),
            renewal_id INTEGER REFERENCES licensing_renewals (id),
            variation_id INTEGER REFERENCES licensing_variations (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('initial', 'renewal', 'variation')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 1),
            paid_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            CHECK ((kind = 'initial' AND renewal_id IS NULL
                    AND variation_id IS NULL)
                   OR (kind = 'renewal' AND renewal_id IS NOT NULL
                       AND variation_id IS NULL)
                   OR (kind = 'variation' AND variation_id IS NOT NULL
                       AND renewal_id IS NULL))
        );
        CREATE INDEX idx_licensing_fees_licence
            ON licensing_fee_payments (licence_id, kind, paid_on);
        CREATE INDEX idx_licensing_fees_paid
            ON licensing_fee_payments (paid_on, kind);
        """,
    ),
    (
        53,
        """
        CREATE TABLE insurance_policies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER REFERENCES venues (id),
            renewed_from_id INTEGER REFERENCES insurance_policies (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('public_liability',
                                'employers_liability', 'property',
                                'business_interruption',
                                'cancellation', 'equipment', 'motor',
                                'cyber', 'trustee', 'other')),
            insurer TEXT NOT NULL,
            broker TEXT NOT NULL DEFAULT '',
            policy_number TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'quoted'
                CHECK (status IN ('quoted', 'active', 'cancelled',
                                  'lapsed', 'expired', 'renewed',
                                  'declined')),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            sum_insured_cents INTEGER NOT NULL
                CHECK (sum_insured_cents >= 1),
            excess_cents INTEGER NOT NULL DEFAULT 0
                CHECK (excess_cents >= 0),
            premium_cents INTEGER NOT NULL CHECK (premium_cents >= 1),
            original_premium_cents INTEGER NOT NULL
                CHECK (original_premium_cents >= 1),
            instalment_count INTEGER NOT NULL DEFAULT 1
                CHECK (instalment_count BETWEEN 1 AND 24),
            notification_days INTEGER NOT NULL DEFAULT 30
                CHECK (notification_days BETWEEN 1 AND 365),
            bound_on TEXT,
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            cancellation_kind TEXT
                CHECK (cancellation_kind IS NULL
                       OR cancellation_kind IN ('insured', 'insurer')),
            earned_premium_cents INTEGER
                CHECK (earned_premium_cents IS NULL
                       OR earned_premium_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on),
            CHECK (excess_cents <= sum_insured_cents),
            CHECK (bound_on IS NULL OR bound_on <= ends_on),
            CHECK (status <> 'active' OR bound_on IS NOT NULL),
            CHECK (status NOT IN ('cancelled', 'lapsed')
                   OR (status_on IS NOT NULL
                       AND earned_premium_cents IS NOT NULL)),
            CHECK (status <> 'cancelled'
                   OR cancellation_kind IS NOT NULL)
        );
        CREATE UNIQUE INDEX idx_insurance_policies_number
            ON insurance_policies (insurer, policy_number)
            WHERE policy_number <> '';
        CREATE INDEX idx_insurance_policies_venue
            ON insurance_policies (venue_id, kind, status);
        CREATE INDEX idx_insurance_policies_expiry
            ON insurance_policies (status, ends_on);
        CREATE INDEX idx_insurance_policies_renewed_from
            ON insurance_policies (renewed_from_id, status);

        CREATE TABLE insurance_endorsements (
            id INTEGER PRIMARY KEY,
            policy_id INTEGER NOT NULL
                REFERENCES insurance_policies (id),
            effective_on TEXT NOT NULL,
            description TEXT NOT NULL,
            annual_premium_delta_cents INTEGER NOT NULL DEFAULT 0,
            adjustment_cents INTEGER NOT NULL DEFAULT 0,
            old_sum_insured_cents INTEGER NOT NULL,
            new_sum_insured_cents INTEGER NOT NULL
                CHECK (new_sum_insured_cents >= 1),
            old_excess_cents INTEGER NOT NULL,
            new_excess_cents INTEGER NOT NULL
                CHECK (new_excess_cents >= 0),
            CHECK (new_excess_cents <= new_sum_insured_cents)
        );
        CREATE INDEX idx_insurance_endorsements_policy
            ON insurance_endorsements (policy_id, effective_on, id);

        CREATE TABLE insurance_instalments (
            id INTEGER PRIMARY KEY,
            policy_id INTEGER NOT NULL
                REFERENCES insurance_policies (id),
            endorsement_id INTEGER
                REFERENCES insurance_endorsements (id),
            sequence INTEGER NOT NULL CHECK (sequence >= 1),
            kind TEXT NOT NULL DEFAULT 'initial'
                CHECK (kind IN ('initial', 'endorsement')),
            due_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'void')),
            CHECK ((kind = 'initial' AND endorsement_id IS NULL)
                   OR (kind = 'endorsement'
                       AND endorsement_id IS NOT NULL)),
            UNIQUE (policy_id, sequence)
        );
        CREATE INDEX idx_insurance_instalments_policy
            ON insurance_instalments (policy_id, status, due_on);
        CREATE INDEX idx_insurance_instalments_due
            ON insurance_instalments (status, due_on);

        CREATE TABLE insurance_premium_payments (
            id INTEGER PRIMARY KEY,
            policy_id INTEGER NOT NULL
                REFERENCES insurance_policies (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('premium', 'refund')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 1),
            paid_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_insurance_premium_policy
            ON insurance_premium_payments (policy_id, kind, paid_on);
        CREATE INDEX idx_insurance_premium_paid
            ON insurance_premium_payments (paid_on, kind);

        CREATE TABLE insurance_claims (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            policy_id INTEGER NOT NULL
                REFERENCES insurance_policies (id),
            venue_id INTEGER REFERENCES venues (id),
            claimant TEXT NOT NULL,
            claimant_contact TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'notified'
                CHECK (status IN ('notified', 'investigating',
                                  'reserved', 'settled', 'denied',
                                  'withdrawn', 'reopened')),
            incident_on TEXT NOT NULL,
            notified_on TEXT NOT NULL,
            notification_deadline_on TEXT NOT NULL,
            late_notification INTEGER NOT NULL DEFAULT 0
                CHECK (late_notification IN (0, 1)),
            late_reason TEXT NOT NULL DEFAULT '',
            estimated_cents INTEGER NOT NULL DEFAULT 0
                CHECK (estimated_cents >= 0),
            excess_cents INTEGER NOT NULL DEFAULT 0
                CHECK (excess_cents >= 0),
            excess_applied_cents INTEGER NOT NULL DEFAULT 0
                CHECK (excess_applied_cents >= 0),
            reserve_cents INTEGER NOT NULL DEFAULT 0
                CHECK (reserve_cents >= 0),
            closed_on TEXT,
            status_on TEXT NOT NULL,
            status_note TEXT NOT NULL DEFAULT '',
            CHECK (notified_on >= incident_on),
            CHECK (excess_applied_cents <= excess_cents),
            CHECK (late_notification = 0 OR late_reason <> ''),
            CHECK (status NOT IN ('settled', 'denied', 'withdrawn')
                   OR closed_on IS NOT NULL),
            CHECK (status <> 'settled' OR reserve_cents = 0)
        );
        CREATE INDEX idx_insurance_claims_policy
            ON insurance_claims (policy_id, status, incident_on);
        CREATE INDEX idx_insurance_claims_venue
            ON insurance_claims (venue_id, status, incident_on);
        CREATE INDEX idx_insurance_claims_status
            ON insurance_claims (status, notified_on);

        CREATE TABLE insurance_claim_reserves (
            id INTEGER PRIMARY KEY,
            claim_id INTEGER NOT NULL
                REFERENCES insurance_claims (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('reserve', 'settlement', 'release')),
            delta_cents INTEGER NOT NULL CHECK (delta_cents <> 0),
            reserve_after_cents INTEGER NOT NULL
                CHECK (reserve_after_cents >= 0),
            moved_on TEXT NOT NULL,
            reason TEXT NOT NULL
        );
        CREATE INDEX idx_insurance_reserves_claim
            ON insurance_claim_reserves (claim_id, moved_on, id);

        CREATE TABLE insurance_claim_payments (
            id INTEGER PRIMARY KEY,
            claim_id INTEGER NOT NULL
                REFERENCES insurance_claims (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('settlement', 'costs', 'recovery')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 1),
            paid_on TEXT NOT NULL,
            party TEXT NOT NULL DEFAULT '',
            reference TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_insurance_claim_payments_claim
            ON insurance_claim_payments (claim_id, kind, paid_on);
        CREATE INDEX idx_insurance_claim_payments_paid
            ON insurance_claim_payments (paid_on, kind);
        """,
    ),
    (
        54,
        """
        CREATE TABLE volunteers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL DEFAULT '',
            date_of_birth TEXT,
            emergency_name TEXT NOT NULL DEFAULT '',
            emergency_phone TEXT NOT NULL DEFAULT '',
            emergency_relation TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'applied'
                CHECK (status IN ('applied', 'interviewed', 'checked',
                                  'trained', 'active', 'suspended',
                                  'left', 'rejected')),
            applied_on TEXT NOT NULL,
            status_on TEXT NOT NULL,
            status_note TEXT NOT NULL DEFAULT '',
            interview_on TEXT,
            interviewer TEXT NOT NULL DEFAULT '',
            check_kind TEXT NOT NULL DEFAULT 'dbs_enhanced'
                CHECK (check_kind IN ('dbs_basic', 'dbs_standard',
                                      'dbs_enhanced', 'background',
                                      'right_to_volunteer')),
            check_status TEXT NOT NULL DEFAULT 'not_started'
                CHECK (check_status IN ('not_started', 'pending',
                                        'clear', 'barred', 'expired')),
            check_reference TEXT NOT NULL DEFAULT '',
            check_issued_on TEXT,
            check_expires_on TEXT,
            max_hours_per_week INTEGER NOT NULL DEFAULT 16
                CHECK (max_hours_per_week BETWEEN 1 AND 40),
            min_rest_hours INTEGER NOT NULL DEFAULT 11
                CHECK (min_rest_hours BETWEEN 0 AND 72),
            suspended_from TEXT
                CHECK (suspended_from IS NULL
                       OR suspended_from IN ('checked', 'trained',
                                             'active')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
                DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (status_on >= applied_on),
            CHECK (interview_on IS NULL OR interview_on >= applied_on),
            CHECK (check_expires_on IS NULL OR check_issued_on IS NULL
                   OR check_expires_on >= check_issued_on),
            CHECK (check_status <> 'clear'
                   OR (check_reference <> ''
                       AND check_issued_on IS NOT NULL
                       AND check_expires_on IS NOT NULL)),
            CHECK (status <> 'suspended' OR suspended_from IS NOT NULL),
            CHECK (date_of_birth IS NULL OR date_of_birth < applied_on)
        );
        CREATE INDEX idx_volunteers_status
            ON volunteers (status, code);
        CREATE INDEX idx_volunteers_check_expiry
            ON volunteers (check_status, check_expires_on);

        CREATE TABLE volunteer_roles (
            volunteer_id INTEGER NOT NULL REFERENCES volunteers (id),
            role TEXT NOT NULL
                CHECK (role IN ('usher', 'box_office', 'cloakroom',
                                'programme_seller', 'tour_guide',
                                'access_host', 'backstage', 'costume',
                                'props', 'set_build', 'archive',
                                'education', 'driver', 'other')),
            PRIMARY KEY (volunteer_id, role)
        );
        CREATE INDEX idx_volunteer_roles_role
            ON volunteer_roles (role, volunteer_id);

        CREATE TABLE volunteer_skills (
            volunteer_id INTEGER NOT NULL REFERENCES volunteers (id),
            skill TEXT NOT NULL
                CHECK (skill IN ('first_aid', 'sign_language',
                                 'languages', 'driving', 'sewing',
                                 'carpentry', 'painting', 'archiving',
                                 'teaching', 'sound', 'lighting',
                                 'cash_handling', 'other')),
            PRIMARY KEY (volunteer_id, skill)
        );
        CREATE INDEX idx_volunteer_skills_skill
            ON volunteer_skills (skill, volunteer_id);

        CREATE TABLE volunteer_references (
            id INTEGER PRIMARY KEY,
            volunteer_id INTEGER NOT NULL REFERENCES volunteers (id),
            name TEXT NOT NULL,
            contact TEXT NOT NULL DEFAULT '',
            relation TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'requested'
                CHECK (status IN ('requested', 'received', 'declined')),
            requested_on TEXT NOT NULL,
            received_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (received_on IS NULL OR received_on >= requested_on),
            CHECK (status <> 'received' OR received_on IS NOT NULL)
        );
        CREATE INDEX idx_volunteer_references_volunteer
            ON volunteer_references (volunteer_id, status, id);

        CREATE TABLE volunteer_training_courses (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('safeguarding', 'fire_safety',
                                'first_aid', 'manual_handling',
                                'customer_service', 'access_awareness',
                                'food_hygiene', 'other')),
            provider TEXT NOT NULL DEFAULT '',
            validity_months INTEGER NOT NULL DEFAULT 12
                CHECK (validity_months BETWEEN 0 AND 120),
            duration_minutes INTEGER NOT NULL DEFAULT 60
                CHECK (duration_minutes BETWEEN 1 AND 10080),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_volunteer_courses_kind
            ON volunteer_training_courses (kind, status, code);

        CREATE TABLE volunteer_training_completions (
            id INTEGER PRIMARY KEY,
            volunteer_id INTEGER NOT NULL REFERENCES volunteers (id),
            course_id INTEGER NOT NULL
                REFERENCES volunteer_training_courses (id),
            completed_on TEXT NOT NULL,
            expires_on TEXT,
            outcome TEXT NOT NULL DEFAULT 'passed'
                CHECK (outcome IN ('passed', 'failed')),
            assessor TEXT NOT NULL DEFAULT '',
            score_percent INTEGER
                CHECK (score_percent IS NULL
                       OR score_percent BETWEEN 0 AND 100),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (expires_on IS NULL OR expires_on >= completed_on)
        );
        CREATE INDEX idx_volunteer_completions_volunteer
            ON volunteer_training_completions
               (volunteer_id, outcome, expires_on);
        CREATE INDEX idx_volunteer_completions_course
            ON volunteer_training_completions (course_id, completed_on);
        CREATE INDEX idx_volunteer_completions_expiry
            ON volunteer_training_completions (outcome, expires_on);

        CREATE TABLE volunteer_opportunities (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'performance'
                CHECK (kind IN ('performance', 'event', 'workshop',
                                'tour', 'maintenance', 'fundraiser',
                                'other')),
            venue_id INTEGER REFERENCES venues (id),
            performance_id INTEGER REFERENCES performances (id),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            signup_deadline_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'open', 'closed',
                                  'completed', 'cancelled')),
            travel_cap_cents INTEGER NOT NULL DEFAULT 1500
                CHECK (travel_cap_cents BETWEEN 0 AND 1000000),
            meal_cap_cents INTEGER NOT NULL DEFAULT 1000
                CHECK (meal_cap_cents BETWEEN 0 AND 1000000),
            status_on TEXT NOT NULL,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_at > starts_at),
            CHECK (signup_deadline_at <= starts_at),
            CHECK (kind <> 'performance' OR performance_id IS NOT NULL)
        );
        CREATE INDEX idx_volunteer_opportunities_status
            ON volunteer_opportunities (status, starts_at);
        CREATE INDEX idx_volunteer_opportunities_performance
            ON volunteer_opportunities (performance_id, starts_at);
        CREATE INDEX idx_volunteer_opportunities_venue
            ON volunteer_opportunities (venue_id, starts_at);

        CREATE TABLE volunteer_opportunity_roles (
            id INTEGER PRIMARY KEY,
            opportunity_id INTEGER NOT NULL
                REFERENCES volunteer_opportunities (id),
            role TEXT NOT NULL
                CHECK (role IN ('usher', 'box_office', 'cloakroom',
                                'programme_seller', 'tour_guide',
                                'access_host', 'backstage', 'costume',
                                'props', 'set_build', 'archive',
                                'education', 'driver', 'other')),
            capacity INTEGER NOT NULL DEFAULT 1
                CHECK (capacity BETWEEN 1 AND 500),
            requires_check INTEGER NOT NULL DEFAULT 1
                CHECK (requires_check IN (0, 1)),
            required_training_kind TEXT
                CHECK (required_training_kind IS NULL
                       OR required_training_kind IN
                          ('safeguarding', 'fire_safety', 'first_aid',
                           'manual_handling', 'customer_service',
                           'access_awareness', 'food_hygiene',
                           'other')),
            required_skill TEXT
                CHECK (required_skill IS NULL
                       OR required_skill IN
                          ('first_aid', 'sign_language', 'languages',
                           'driving', 'sewing', 'carpentry',
                           'painting', 'archiving', 'teaching',
                           'sound', 'lighting', 'cash_handling',
                           'other')),
            min_age INTEGER NOT NULL DEFAULT 16
                CHECK (min_age BETWEEN 14 AND 99),
            UNIQUE (opportunity_id, role)
        );
        CREATE INDEX idx_volunteer_opp_roles_opp
            ON volunteer_opportunity_roles (opportunity_id, role);

        CREATE TABLE volunteer_signups (
            id INTEGER PRIMARY KEY,
            volunteer_id INTEGER NOT NULL REFERENCES volunteers (id),
            opportunity_role_id INTEGER NOT NULL
                REFERENCES volunteer_opportunity_roles (id),
            status TEXT NOT NULL DEFAULT 'signed_up'
                CHECK (status IN ('signed_up', 'waitlisted',
                                  'cancelled')),
            signed_up_on TEXT NOT NULL,
            cancelled_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            attendance TEXT NOT NULL DEFAULT 'pending'
                CHECK (attendance IN ('pending', 'attended', 'late',
                                      'no_show', 'excused')),
            attendance_on TEXT,
            checked_in_at TEXT,
            checked_out_at TEXT,
            credited_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (credited_minutes BETWEEN 0 AND 10080),
            strikes INTEGER NOT NULL DEFAULT 0
                CHECK (strikes BETWEEN 0 AND 10),
            strike_voided INTEGER NOT NULL DEFAULT 0
                CHECK (strike_voided IN (0, 1)),
            strike_note TEXT NOT NULL DEFAULT '',
            CHECK (cancelled_on IS NULL OR cancelled_on >= signed_up_on),
            CHECK (status <> 'cancelled' OR cancelled_on IS NOT NULL),
            CHECK (checked_out_at IS NULL OR checked_in_at IS NULL
                   OR checked_out_at > checked_in_at),
            CHECK (attendance IN ('pending', 'no_show', 'excused')
                   OR credited_minutes >= 1)
        );
        CREATE UNIQUE INDEX idx_volunteer_signups_live
            ON volunteer_signups (volunteer_id, opportunity_role_id)
            WHERE status IN ('signed_up', 'waitlisted');
        CREATE INDEX idx_volunteer_signups_volunteer
            ON volunteer_signups (volunteer_id, status, id);
        CREATE INDEX idx_volunteer_signups_role
            ON volunteer_signups (opportunity_role_id, status, id);
        CREATE INDEX idx_volunteer_signups_attendance
            ON volunteer_signups (attendance, attendance_on);

        CREATE TABLE volunteer_expense_claims (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            signup_id INTEGER NOT NULL
                REFERENCES volunteer_signups (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('travel', 'meals', 'other')),
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 1000000),
            description TEXT NOT NULL DEFAULT '',
            receipt_reference TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'submitted'
                CHECK (status IN ('submitted', 'approved',
                                  'rejected', 'paid')),
            submitted_on TEXT NOT NULL,
            submitted_by TEXT NOT NULL,
            decided_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            paid_on TEXT,
            payment_reference TEXT NOT NULL DEFAULT '',
            CHECK (decided_on IS NULL OR decided_on >= submitted_on),
            CHECK (paid_on IS NULL OR decided_on IS NULL
                   OR paid_on >= decided_on),
            CHECK (status = 'submitted'
                   OR (decided_on IS NOT NULL AND decided_by <> '')),
            CHECK (status <> 'paid' OR paid_on IS NOT NULL)
        );
        CREATE INDEX idx_volunteer_expenses_signup
            ON volunteer_expense_claims (signup_id, kind, status);
        CREATE INDEX idx_volunteer_expenses_status
            ON volunteer_expense_claims (status, submitted_on);

        CREATE TABLE volunteer_milestones (
            id INTEGER PRIMARY KEY,
            volunteer_id INTEGER NOT NULL REFERENCES volunteers (id),
            threshold_hours INTEGER NOT NULL
                CHECK (threshold_hours IN (10, 25, 50, 100, 250, 500)),
            badge TEXT NOT NULL,
            awarded_on TEXT NOT NULL,
            total_minutes INTEGER NOT NULL CHECK (total_minutes >= 0),
            UNIQUE (volunteer_id, threshold_hours)
        );
        CREATE INDEX idx_volunteer_milestones_volunteer
            ON volunteer_milestones (volunteer_id, threshold_hours);
        """,
    ),
    (
        55,
        """
        CREATE TABLE grant_funders (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('arts_council', 'local_authority', 'trust',
                                'foundation', 'corporate', 'lottery', 'other')),
            contact_name TEXT NOT NULL DEFAULT '',
            contact_email TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'closed')),
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
                DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_grant_funders_status ON grant_funders (status, code);

        CREATE TABLE grant_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            funder_id INTEGER NOT NULL REFERENCES grant_funders (id),
            title TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('project', 'core', 'capital', 'touring',
                                'education', 'access', 'other')),
            opens_on TEXT NOT NULL,
            deadline_on TEXT NOT NULL,
            decision_on TEXT,
            min_award_cents INTEGER NOT NULL
                CHECK (min_award_cents BETWEEN 1 AND 10000000000),
            max_award_cents INTEGER NOT NULL
                CHECK (max_award_cents BETWEEN 1 AND 10000000000),
            match_bp INTEGER NOT NULL DEFAULT 0
                CHECK (match_bp BETWEEN 0 AND 9000),
            min_score INTEGER NOT NULL DEFAULT 60
                CHECK (min_score BETWEEN 0 AND 100),
            eligibility TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'open', 'closed', 'cancelled')),
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (deadline_on >= opens_on),
            CHECK (decision_on IS NULL OR decision_on > deadline_on),
            CHECK (max_award_cents >= min_award_cents)
        );
        CREATE INDEX idx_grant_programmes_funder
            ON grant_programmes (funder_id, status, deadline_on);
        CREATE INDEX idx_grant_programmes_status
            ON grant_programmes (status, deadline_on);

        CREATE TABLE grant_applications (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES grant_programmes (id),
            production_id INTEGER REFERENCES productions (id),
            title TEXT NOT NULL,
            requested_cents INTEGER NOT NULL
                CHECK (requested_cents BETWEEN 1 AND 10000000000),
            total_project_cents INTEGER NOT NULL
                CHECK (total_project_cents BETWEEN 1 AND 10000000000),
            match_pledged_cents INTEGER NOT NULL DEFAULT 0
                CHECK (match_pledged_cents BETWEEN 0 AND 10000000000),
            summary TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'submitted', 'under_assessment',
                                  'shortlisted', 'awarded', 'rejected',
                                  'withdrawn')),
            submitted_on TEXT,
            submitted_by TEXT NOT NULL DEFAULT '',
            assessor TEXT NOT NULL DEFAULT '',
            score INTEGER CHECK (score IS NULL OR score BETWEEN 0 AND 100),
            recommendation TEXT
                CHECK (recommendation IS NULL
                       OR recommendation IN ('fund', 'reserve', 'reject')),
            assessed_on TEXT,
            assessment_note TEXT NOT NULL DEFAULT '',
            decided_on TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (requested_cents <= total_project_cents),
            CHECK (status = 'draft' OR status = 'withdrawn'
                   OR submitted_on IS NOT NULL),
            CHECK (assessed_on IS NULL OR submitted_on IS NULL
                   OR assessed_on >= submitted_on)
        );
        CREATE INDEX idx_grant_applications_programme
            ON grant_applications (programme_id, status, code);
        CREATE INDEX idx_grant_applications_production
            ON grant_applications (production_id, status);

        CREATE TABLE grant_awards (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            application_id INTEGER NOT NULL REFERENCES grant_applications (id),
            awarded_cents INTEGER NOT NULL
                CHECK (awarded_cents BETWEEN 1 AND 10000000000),
            original_cents INTEGER NOT NULL
                CHECK (original_cents BETWEEN 1 AND 10000000000),
            match_required_cents INTEGER NOT NULL DEFAULT 0
                CHECK (match_required_cents BETWEEN 0 AND 10000000000),
            match_bp INTEGER NOT NULL DEFAULT 0
                CHECK (match_bp BETWEEN 0 AND 9000),
            status TEXT NOT NULL DEFAULT 'offered'
                CHECK (status IN ('offered', 'accepted', 'active', 'suspended',
                                  'completed', 'closed', 'terminated',
                                  'declined')),
            awarded_on TEXT NOT NULL,
            accept_by_on TEXT NOT NULL,
            accepted_on TEXT,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            closed_on TEXT,
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            conditions_text TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (accept_by_on >= awarded_on),
            CHECK (ends_on >= starts_on),
            CHECK (accepted_on IS NULL OR accepted_on >= awarded_on),
            CHECK (status NOT IN ('active', 'suspended', 'completed', 'closed')
                   OR accepted_on IS NOT NULL)
        );
        CREATE INDEX idx_grant_awards_application
            ON grant_awards (application_id, id);
        CREATE INDEX idx_grant_awards_status
            ON grant_awards (status, ends_on);

        CREATE TABLE grant_conditions (
            id INTEGER PRIMARY KEY,
            award_id INTEGER NOT NULL REFERENCES grant_awards (id),
            title TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('precedent', 'subsequent', 'reporting',
                                'financial', 'other')),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'met', 'waived', 'breached')),
            decided_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            evidence TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status = 'pending' OR decided_on IS NOT NULL),
            CHECK (status <> 'met' OR evidence <> '')
        );
        CREATE INDEX idx_grant_conditions_award
            ON grant_conditions (award_id, status, due_on);

        CREATE TABLE grant_milestones (
            id INTEGER PRIMARY KEY,
            award_id INTEGER NOT NULL REFERENCES grant_awards (id),
            code TEXT NOT NULL,
            title TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'achieved', 'missed', 'waived')),
            decided_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            evidence TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (award_id, code),
            CHECK (status = 'pending' OR decided_on IS NOT NULL),
            CHECK (status <> 'achieved' OR evidence <> '')
        );
        CREATE INDEX idx_grant_milestones_award
            ON grant_milestones (award_id, status, due_on);

        CREATE TABLE grant_tranches (
            id INTEGER PRIMARY KEY,
            award_id INTEGER NOT NULL REFERENCES grant_awards (id),
            sequence INTEGER NOT NULL CHECK (sequence BETWEEN 1 AND 24),
            label TEXT NOT NULL,
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 10000000000),
            share_bp INTEGER
                CHECK (share_bp IS NULL OR share_bp BETWEEN 1 AND 10000),
            milestone_id INTEGER REFERENCES grant_milestones (id),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'claimed', 'paid', 'withheld',
                                  'cancelled')),
            claimed_on TEXT,
            claimed_by TEXT NOT NULL DEFAULT '',
            paid_on TEXT,
            payment_reference TEXT NOT NULL DEFAULT '',
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            UNIQUE (award_id, sequence),
            CHECK (status NOT IN ('claimed', 'paid') OR claimed_on IS NOT NULL),
            CHECK (status <> 'paid' OR paid_on IS NOT NULL),
            CHECK (paid_on IS NULL OR claimed_on IS NULL OR paid_on >= claimed_on)
        );
        CREATE INDEX idx_grant_tranches_award
            ON grant_tranches (award_id, sequence);
        CREATE INDEX idx_grant_tranches_status
            ON grant_tranches (status, award_id);

        CREATE TABLE grant_spend (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            award_id INTEGER NOT NULL REFERENCES grant_awards (id),
            spent_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 10000000000),
            category TEXT NOT NULL
                CHECK (category IN ('artistic', 'production', 'staffing',
                                    'access', 'marketing', 'capital',
                                    'overhead', 'other')),
            description TEXT NOT NULL DEFAULT '',
            evidence_reference TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'submitted'
                CHECK (status IN ('submitted', 'verified', 'rejected')),
            submitted_by TEXT NOT NULL,
            decided_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (status = 'submitted'
                   OR (decided_on IS NOT NULL AND decided_by <> '')),
            CHECK (decided_on IS NULL OR decided_on >= spent_on)
        );
        CREATE INDEX idx_grant_spend_award
            ON grant_spend (award_id, status, spent_on);

        CREATE TABLE grant_match_contributions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            award_id INTEGER NOT NULL REFERENCES grant_awards (id),
            source TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('cash', 'in_kind')),
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 10000000000),
            pledged_on TEXT NOT NULL,
            received_on TEXT,
            verified_on TEXT,
            status TEXT NOT NULL DEFAULT 'pledged'
                CHECK (status IN ('pledged', 'received', 'verified', 'rejected')),
            submitted_by TEXT NOT NULL,
            decided_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (received_on IS NULL OR received_on >= pledged_on),
            CHECK (verified_on IS NULL OR received_on IS NULL
                   OR verified_on >= received_on),
            CHECK (status <> 'verified' OR verified_on IS NOT NULL)
        );
        CREATE INDEX idx_grant_match_award
            ON grant_match_contributions (award_id, status, kind);

        CREATE TABLE grant_reports (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            award_id INTEGER NOT NULL REFERENCES grant_awards (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('interim', 'final', 'financial', 'audience',
                                'evaluation', 'other')),
            due_on TEXT NOT NULL,
            period_starts_on TEXT,
            period_ends_on TEXT,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'submitted', 'accepted',
                                  'returned')),
            submitted_on TEXT,
            submitted_by TEXT NOT NULL DEFAULT '',
            late_days INTEGER NOT NULL DEFAULT 0 CHECK (late_days >= 0),
            decided_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (period_ends_on IS NULL OR period_starts_on IS NULL
                   OR period_ends_on >= period_starts_on),
            CHECK (status NOT IN ('submitted', 'accepted', 'returned')
                   OR submitted_on IS NOT NULL),
            CHECK (decided_on IS NULL OR submitted_on IS NULL
                   OR decided_on >= submitted_on)
        );
        CREATE INDEX idx_grant_reports_award
            ON grant_reports (award_id, status, due_on);
        CREATE INDEX idx_grant_reports_due
            ON grant_reports (status, due_on);

        CREATE TABLE grant_variations (
            id INTEGER PRIMARY KEY,
            award_id INTEGER NOT NULL REFERENCES grant_awards (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('amount', 'dates', 'scope', 'match_rate')),
            status TEXT NOT NULL DEFAULT 'requested'
                CHECK (status IN ('requested', 'approved', 'rejected')),
            requested_on TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            reason TEXT NOT NULL,
            old_amount_cents INTEGER NOT NULL,
            new_amount_cents INTEGER
                CHECK (new_amount_cents IS NULL
                       OR new_amount_cents BETWEEN 1 AND 10000000000),
            old_ends_on TEXT NOT NULL,
            new_ends_on TEXT,
            old_match_bp INTEGER NOT NULL,
            new_match_bp INTEGER
                CHECK (new_match_bp IS NULL OR new_match_bp BETWEEN 0 AND 9000),
            scope_note TEXT NOT NULL DEFAULT '',
            decided_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (kind <> 'amount' OR new_amount_cents IS NOT NULL),
            CHECK (kind <> 'dates' OR new_ends_on IS NOT NULL),
            CHECK (kind <> 'match_rate' OR new_match_bp IS NOT NULL),
            CHECK (status = 'requested' OR decided_on IS NOT NULL)
        );
        CREATE INDEX idx_grant_variations_award
            ON grant_variations (award_id, status, requested_on);

        CREATE TABLE grant_clawbacks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            award_id INTEGER NOT NULL REFERENCES grant_awards (id),
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 10000000000),
            reason TEXT NOT NULL
                CHECK (reason IN ('underspend', 'breach', 'ineligible_spend',
                                  'duplicate_funding', 'other')),
            status TEXT NOT NULL DEFAULT 'demanded'
                CHECK (status IN ('demanded', 'part_paid', 'paid', 'waived',
                                  'written_off')),
            demanded_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            demanded_by TEXT NOT NULL,
            settled_on TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (due_on >= demanded_on),
            CHECK (status IN ('demanded', 'part_paid') OR settled_on IS NOT NULL)
        );
        CREATE INDEX idx_grant_clawbacks_award
            ON grant_clawbacks (award_id, status, due_on);

        CREATE TABLE grant_clawback_payments (
            id INTEGER PRIMARY KEY,
            clawback_id INTEGER NOT NULL REFERENCES grant_clawbacks (id),
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 10000000000),
            paid_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            recorded_by TEXT NOT NULL
        );
        CREATE INDEX idx_grant_clawback_payments_clawback
            ON grant_clawback_payments (clawback_id, paid_on);
        """,
    ),
    (
        56,
        """
        CREATE TABLE sponsor_licences (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            holder_name TEXT NOT NULL,
            licence_number TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'applied'
                CHECK (status IN ('applied', 'active', 'suspended', 'revoked',
                                  'expired')),
            rating TEXT CHECK (rating IS NULL OR rating IN ('A', 'B')),
            issued_on TEXT,
            expires_on TEXT,
            allocation_total INTEGER NOT NULL DEFAULT 0
                CHECK (allocation_total BETWEEN 0 AND 10000),
            authorising_officer TEXT NOT NULL DEFAULT '',
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
                DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
            CHECK (expires_on IS NULL OR issued_on IS NULL
                   OR expires_on > issued_on),
            CHECK (status <> 'active'
                   OR (licence_number <> '' AND issued_on IS NOT NULL
                       AND expires_on IS NOT NULL AND rating IS NOT NULL))
        );
        CREATE UNIQUE INDEX idx_sponsor_licences_number
            ON sponsor_licences (licence_number) WHERE licence_number <> '';
        CREATE INDEX idx_sponsor_licences_status
            ON sponsor_licences (status, expires_on);

        CREATE TABLE immigration_applications (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            person_id INTEGER NOT NULL REFERENCES people (id),
            production_id INTEGER REFERENCES productions (id),
            licence_id INTEGER REFERENCES sponsor_licences (id),
            certificate_id INTEGER,
            route TEXT NOT NULL
                CHECK (route IN ('creative_worker', 'skilled_worker',
                                 'global_talent', 'permitted_paid_engagement',
                                 'student', 'other')),
            job_title TEXT NOT NULL DEFAULT '',
            salary_cents INTEGER NOT NULL DEFAULT 0
                CHECK (salary_cents BETWEEN 0 AND 10000000000),
            engagement_starts_on TEXT NOT NULL,
            engagement_ends_on TEXT NOT NULL,
            passport_country TEXT NOT NULL DEFAULT '',
            passport_expires_on TEXT,
            in_country INTEGER NOT NULL DEFAULT 0 CHECK (in_country IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'ready', 'submitted', 'biometrics',
                                  'granted', 'refused', 'appeal', 'withdrawn',
                                  'curtailed', 'expired')),
            submitted_on TEXT,
            submitted_by TEXT NOT NULL DEFAULT '',
            biometrics_on TEXT,
            decided_on TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            valid_from TEXT,
            valid_until TEXT,
            conditions_text TEXT NOT NULL DEFAULT '',
            refusal_reasons TEXT NOT NULL DEFAULT '',
            appeal_by_on TEXT,
            appeal_on TEXT,
            appeal_grounds TEXT NOT NULL DEFAULT '',
            appeal_outcome TEXT
                CHECK (appeal_outcome IS NULL
                       OR appeal_outcome IN ('allowed', 'dismissed', 'withdrawn')),
            appeal_decided_on TEXT,
            entered_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (engagement_ends_on >= engagement_starts_on),
            CHECK (valid_until IS NULL OR valid_from IS NULL
                   OR valid_until >= valid_from),
            CHECK (status NOT IN ('submitted', 'biometrics', 'granted', 'refused',
                                  'appeal', 'curtailed', 'expired')
                   OR submitted_on IS NOT NULL),
            CHECK (status NOT IN ('granted', 'curtailed', 'expired')
                   OR (valid_from IS NOT NULL AND valid_until IS NOT NULL)),
            CHECK (route NOT IN ('creative_worker', 'skilled_worker')
                   OR licence_id IS NOT NULL)
        );
        CREATE INDEX idx_immigration_applications_person
            ON immigration_applications (person_id, status, engagement_starts_on);
        CREATE INDEX idx_immigration_applications_production
            ON immigration_applications (production_id, status);
        CREATE INDEX idx_immigration_applications_status
            ON immigration_applications (status, valid_until);

        CREATE TABLE certificates_of_sponsorship (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            reference TEXT NOT NULL UNIQUE,
            licence_id INTEGER NOT NULL REFERENCES sponsor_licences (id),
            application_id INTEGER NOT NULL
                REFERENCES immigration_applications (id),
            status TEXT NOT NULL DEFAULT 'assigned'
                CHECK (status IN ('assigned', 'used', 'withdrawn', 'expired')),
            assigned_on TEXT NOT NULL,
            valid_until TEXT NOT NULL,
            decided_on TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (valid_until >= assigned_on)
        );
        CREATE INDEX idx_certificates_licence
            ON certificates_of_sponsorship (licence_id, status);
        CREATE INDEX idx_certificates_application
            ON certificates_of_sponsorship (application_id, status);

        CREATE TABLE immigration_dependants (
            id INTEGER PRIMARY KEY,
            application_id INTEGER NOT NULL
                REFERENCES immigration_applications (id),
            full_name TEXT NOT NULL,
            relation TEXT NOT NULL
                CHECK (relation IN ('spouse', 'partner', 'child', 'other')),
            date_of_birth TEXT NOT NULL,
            passport_expires_on TEXT,
            status TEXT NOT NULL DEFAULT 'included'
                CHECK (status IN ('included', 'granted', 'refused', 'withdrawn')),
            decided_on TEXT
        );
        CREATE INDEX idx_immigration_dependants_application
            ON immigration_dependants (application_id, status);

        CREATE TABLE immigration_fees (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            application_id INTEGER NOT NULL
                REFERENCES immigration_applications (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('application_fee', 'health_surcharge',
                                'dependant_fee', 'dependant_surcharge',
                                'priority', 'other')),
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 10000000000),
            status TEXT NOT NULL DEFAULT 'due'
                CHECK (status IN ('due', 'paid', 'refund_pending', 'refunded',
                                  'waived')),
            due_on TEXT NOT NULL,
            paid_on TEXT,
            decided_on TEXT,
            reference TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'paid' OR paid_on IS NOT NULL),
            CHECK (paid_on IS NULL OR paid_on >= due_on)
        );
        CREATE INDEX idx_immigration_fees_application
            ON immigration_fees (application_id, status, kind);

        CREATE TABLE right_to_work_checks (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL REFERENCES people (id),
            application_id INTEGER REFERENCES immigration_applications (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('online_share_code', 'manual_document',
                                'employer_checking_service')),
            outcome TEXT NOT NULL
                CHECK (outcome IN ('clear', 'restricted', 'failed')),
            checked_on TEXT NOT NULL,
            checked_by TEXT NOT NULL,
            permission_until TEXT,
            follow_up_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (outcome <> 'clear' OR permission_until IS NOT NULL),
            CHECK (permission_until IS NULL OR permission_until >= checked_on),
            CHECK (follow_up_on IS NULL OR permission_until IS NULL
                   OR follow_up_on <= permission_until)
        );
        CREATE INDEX idx_rtw_checks_person
            ON right_to_work_checks (person_id, outcome, permission_until);

        CREATE TABLE immigration_events (
            id INTEGER PRIMARY KEY,
            application_id INTEGER REFERENCES immigration_applications (id),
            licence_id INTEGER REFERENCES sponsor_licences (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('arrival', 'no_show', 'change_of_circumstances',
                                'absence', 'early_termination', 'address_change')),
            occurred_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            reported_on TEXT,
            reported_by TEXT NOT NULL DEFAULT '',
            late_days INTEGER NOT NULL DEFAULT 0 CHECK (late_days >= 0),
            notes TEXT NOT NULL DEFAULT '',
            CHECK ((application_id IS NULL) <> (licence_id IS NULL)),
            CHECK (due_on >= occurred_on),
            CHECK (reported_on IS NULL OR reported_on >= occurred_on)
        );
        CREATE INDEX idx_immigration_events_due
            ON immigration_events (reported_on, due_on);
        CREATE INDEX idx_immigration_events_application
            ON immigration_events (application_id, due_on);
        """,
    ),
    (
        57,
        """
        CREATE TABLE data_processors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            vendor TEXT NOT NULL,
            service TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'prospect'
                CHECK (status IN ('prospect', 'active', 'suspended', 'retired')),
            dpa_status TEXT NOT NULL DEFAULT 'none'
                CHECK (dpa_status IN ('none', 'sent', 'signed', 'expired')),
            dpa_sent_on TEXT,
            dpa_signed_on TEXT,
            dpa_expires_on TEXT,
            sub_processors INTEGER NOT NULL DEFAULT 0
                CHECK (sub_processors BETWEEN 0 AND 10000),
            review_due_on TEXT,
            last_reviewed_on TEXT,
            country TEXT NOT NULL DEFAULT 'GB',
            transfer_mechanism TEXT NOT NULL DEFAULT 'none'
                CHECK (transfer_mechanism IN
                    ('none', 'adequacy', 'scc', 'derogation')),
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (dpa_status <> 'signed'
                   OR (dpa_signed_on IS NOT NULL AND dpa_expires_on IS NOT NULL
                       AND dpa_expires_on > dpa_signed_on)),
            CHECK (status <> 'active' OR dpa_status = 'signed')
        );
        CREATE INDEX idx_data_processors_status
            ON data_processors (status, dpa_expires_on);
        CREATE INDEX idx_data_processors_review
            ON data_processors (status, review_due_on);

        CREATE TABLE processing_activities (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            purpose TEXT NOT NULL,
            lawful_basis TEXT NOT NULL
                CHECK (lawful_basis IN ('consent', 'contract',
                    'legal_obligation', 'vital_interests', 'public_task',
                    'legitimate_interests')),
            data_categories TEXT NOT NULL DEFAULT '',
            special_category INTEGER NOT NULL DEFAULT 0
                CHECK (special_category IN (0, 1)),
            large_scale INTEGER NOT NULL DEFAULT 0
                CHECK (large_scale IN (0, 1)),
            retention_months INTEGER NOT NULL
                CHECK (retention_months BETWEEN 1 AND 1200),
            owner TEXT NOT NULL,
            processor_id INTEGER REFERENCES data_processors (id),
            consent_purpose TEXT
                CHECK (consent_purpose IS NULL OR consent_purpose IN
                    ('marketing_email', 'marketing_sms', 'marketing_post',
                     'photo_use', 'research')),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'active', 'retired')),
            activated_on TEXT,
            retired_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (lawful_basis <> 'consent' OR consent_purpose IS NOT NULL),
            CHECK (status <> 'active' OR activated_on IS NOT NULL),
            CHECK (status <> 'retired' OR retired_on IS NOT NULL)
        );
        CREATE INDEX idx_processing_activities_status
            ON processing_activities (status, lawful_basis);
        CREATE INDEX idx_processing_activities_processor
            ON processing_activities (processor_id, status);

        CREATE TABLE privacy_dpias (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            activity_id INTEGER NOT NULL REFERENCES processing_activities (id),
            author TEXT NOT NULL,
            risk_level TEXT NOT NULL DEFAULT 'medium'
                CHECK (risk_level IN ('low', 'medium', 'high')),
            mitigations TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'submitted', 'approved', 'rejected')),
            submitted_on TEXT,
            decided_on TEXT,
            approver TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            review_due_on TEXT,
            CHECK (status = 'draft' OR submitted_on IS NOT NULL),
            CHECK (status NOT IN ('approved', 'rejected')
                   OR (decided_on IS NOT NULL AND approver <> '')),
            CHECK (status <> 'approved' OR review_due_on IS NOT NULL),
            CHECK (status <> 'rejected' OR decision_note <> '')
        );
        CREATE INDEX idx_privacy_dpias_activity
            ON privacy_dpias (activity_id, status, review_due_on);

        CREATE TABLE privacy_consents (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL REFERENCES people (id),
            purpose TEXT NOT NULL
                CHECK (purpose IN ('marketing_email', 'marketing_sms',
                    'marketing_post', 'photo_use', 'research')),
            status TEXT NOT NULL DEFAULT 'granted'
                CHECK (status IN ('granted', 'withdrawn', 'superseded')),
            source TEXT NOT NULL,
            captured_on TEXT NOT NULL,
            withdrawn_on TEXT,
            withdrawal_note TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'withdrawn' OR withdrawn_on IS NOT NULL),
            CHECK (withdrawn_on IS NULL OR withdrawn_on >= captured_on)
        );
        CREATE UNIQUE INDEX idx_privacy_consents_live
            ON privacy_consents (person_id, purpose) WHERE status = 'granted';
        CREATE INDEX idx_privacy_consents_person
            ON privacy_consents (person_id, purpose, captured_on);
        CREATE INDEX idx_privacy_consents_purpose
            ON privacy_consents (purpose, status);

        CREATE TABLE suppression_entries (
            id INTEGER PRIMARY KEY,
            channel TEXT NOT NULL
                CHECK (channel IN ('email', 'sms', 'post')),
            value TEXT NOT NULL,
            reason TEXT NOT NULL
                CHECK (reason IN ('opt_out', 'complaint', 'deceased',
                                  'gone_away', 'legal')),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'lifted')),
            added_on TEXT NOT NULL,
            lifted_on TEXT,
            lift_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'lifted'
                   OR (lifted_on IS NOT NULL AND lift_note <> '')),
            CHECK (lifted_on IS NULL OR lifted_on >= added_on)
        );
        CREATE UNIQUE INDEX idx_suppression_live
            ON suppression_entries (channel, value) WHERE status = 'active';
        CREATE INDEX idx_suppression_channel
            ON suppression_entries (channel, status, added_on);

        CREATE TABLE subject_requests (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            person_id INTEGER NOT NULL REFERENCES people (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('access', 'erasure', 'rectification',
                    'portability', 'restriction', 'objection')),
            status TEXT NOT NULL DEFAULT 'received'
                CHECK (status IN ('received', 'verifying', 'in_progress',
                    'fulfilled', 'refused', 'withdrawn')),
            received_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            identity_verified_on TEXT,
            identity_method TEXT NOT NULL DEFAULT '',
            extended_on TEXT,
            extension_reason TEXT NOT NULL DEFAULT '',
            hold_reason TEXT NOT NULL DEFAULT '',
            fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (fee_cents BETWEEN 0 AND 10000000000),
            fee_waived INTEGER NOT NULL DEFAULT 0
                CHECK (fee_waived IN (0, 1)),
            fee_paid_on TEXT,
            response_summary TEXT NOT NULL DEFAULT '',
            records_affected INTEGER NOT NULL DEFAULT 0
                CHECK (records_affected BETWEEN 0 AND 100000000),
            refusal_grounds TEXT NOT NULL DEFAULT '',
            closed_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (due_on >= received_on),
            CHECK (identity_verified_on IS NULL
                   OR identity_verified_on >= received_on),
            CHECK (extended_on IS NULL OR extension_reason <> ''),
            CHECK (status <> 'fulfilled'
                   OR (closed_on IS NOT NULL AND response_summary <> ''
                       AND identity_verified_on IS NOT NULL)),
            CHECK (status <> 'refused'
                   OR (closed_on IS NOT NULL AND refusal_grounds <> ''))
        );
        CREATE INDEX idx_subject_requests_due
            ON subject_requests (status, due_on);
        CREATE INDEX idx_subject_requests_person
            ON subject_requests (person_id, kind, received_on);

        CREATE TABLE legal_holds (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            person_id INTEGER REFERENCES people (id),
            activity_id INTEGER REFERENCES processing_activities (id),
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'released')),
            placed_on TEXT NOT NULL,
            placed_by TEXT NOT NULL,
            released_on TEXT,
            release_note TEXT NOT NULL DEFAULT '',
            CHECK ((person_id IS NULL) <> (activity_id IS NULL)),
            CHECK (status <> 'released'
                   OR (released_on IS NOT NULL AND release_note <> '')),
            CHECK (released_on IS NULL OR released_on >= placed_on)
        );
        CREATE INDEX idx_legal_holds_person
            ON legal_holds (person_id, status);
        CREATE INDEX idx_legal_holds_activity
            ON legal_holds (activity_id, status);

        CREATE TABLE disposal_reviews (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            activity_id INTEGER NOT NULL REFERENCES processing_activities (id),
            period_label TEXT NOT NULL,
            records_due INTEGER NOT NULL
                CHECK (records_due BETWEEN 0 AND 100000000),
            reviewed_on TEXT NOT NULL,
            reviewer TEXT NOT NULL,
            action TEXT NOT NULL
                CHECK (action IN ('deleted', 'anonymised',
                                  'retained_with_reason')),
            reason TEXT NOT NULL DEFAULT '',
            next_review_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (activity_id, period_label),
            CHECK (action <> 'retained_with_reason'
                   OR (reason <> '' AND next_review_on IS NOT NULL
                       AND next_review_on > reviewed_on))
        );
        CREATE INDEX idx_disposal_reviews_activity
            ON disposal_reviews (activity_id, reviewed_on);
        CREATE INDEX idx_disposal_reviews_next
            ON disposal_reviews (next_review_on);

        CREATE TABLE data_breaches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            summary TEXT NOT NULL,
            discovered_at TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('confidentiality', 'integrity',
                                'availability')),
            affected_count INTEGER NOT NULL DEFAULT 0
                CHECK (affected_count BETWEEN 0 AND 100000000),
            special_category INTEGER NOT NULL DEFAULT 0
                CHECK (special_category IN (0, 1)),
            risk TEXT NOT NULL DEFAULT 'medium'
                CHECK (risk IN ('low', 'medium', 'high')),
            regulator_deadline_at TEXT NOT NULL,
            notified_regulator_at TEXT,
            regulator_reference TEXT NOT NULL DEFAULT '',
            subjects_notified_on TEXT,
            contained_at TEXT,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'contained', 'notified', 'closed')),
            root_cause TEXT NOT NULL DEFAULT '',
            lessons TEXT NOT NULL DEFAULT '',
            closed_at TEXT,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (regulator_deadline_at > discovered_at),
            CHECK (notified_regulator_at IS NULL
                   OR notified_regulator_at >= discovered_at),
            CHECK (contained_at IS NULL OR contained_at >= discovered_at),
            CHECK (status <> 'closed'
                   OR (closed_at IS NOT NULL AND root_cause <> ''
                       AND lessons <> '' AND contained_at IS NOT NULL)),
            CHECK (status <> 'closed' OR risk <> 'high'
                   OR subjects_notified_on IS NOT NULL)
        );
        CREATE INDEX idx_data_breaches_status
            ON data_breaches (status, regulator_deadline_at);
        """,
    ),
    (
        58,
        """
        CREATE TABLE armoury_stores (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            venue_id INTEGER REFERENCES venues (id),
            capacity INTEGER NOT NULL DEFAULT 20
                CHECK (capacity BETWEEN 1 AND 10000),
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'quarantined', 'closed')),
            last_inspected_on TEXT,
            inspection_due_on TEXT,
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'closed'
                   OR (status_on IS NOT NULL AND status_note <> ''))
        );
        CREATE INDEX idx_armoury_stores_status
            ON armoury_stores (status, inspection_due_on);
        CREATE INDEX idx_armoury_stores_venue
            ON armoury_stores (venue_id, status);

        CREATE TABLE store_inspections (
            id INTEGER PRIMARY KEY,
            store_id INTEGER NOT NULL REFERENCES armoury_stores (id),
            inspected_on TEXT NOT NULL,
            inspector TEXT NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('pass', 'fail')),
            findings TEXT NOT NULL DEFAULT '',
            next_due_on TEXT,
            CHECK (outcome <> 'fail' OR findings <> ''),
            CHECK (outcome <> 'pass' OR next_due_on IS NOT NULL),
            CHECK (next_due_on IS NULL OR next_due_on > inspected_on)
        );
        CREATE INDEX idx_store_inspections_store
            ON store_inspections (store_id, inspected_on);

        CREATE TABLE armourers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            full_name TEXT NOT NULL,
            person_id INTEGER REFERENCES people (id),
            certificate_number TEXT NOT NULL UNIQUE,
            certificate_kind TEXT NOT NULL DEFAULT 'stage_armourer'
                CHECK (certificate_kind IN ('stage_armourer', 'firearms',
                                            'pyrotechnics', 'other')),
            issued_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'revoked')),
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (expires_on > issued_on),
            CHECK (status = 'active' OR status_note <> '')
        );
        CREATE INDEX idx_armourers_status
            ON armourers (status, expires_on);
        CREATE INDEX idx_armourers_person
            ON armourers (person_id, status);

        CREATE TABLE stage_weapons (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL
                CHECK (kind IN ('blank_pistol', 'blank_revolver', 'blank_rifle',
                                'blank_shotgun', 'edged', 'deactivated', 'other')),
            store_id INTEGER NOT NULL REFERENCES armoury_stores (id),
            serial_number TEXT NOT NULL UNIQUE,
            licence_number TEXT NOT NULL DEFAULT '',
            make_model TEXT NOT NULL DEFAULT '',
            calibre TEXT NOT NULL DEFAULT '',
            acquired_on TEXT,
            proof_due_on TEXT,
            purchase_cents INTEGER NOT NULL DEFAULT 0
                CHECK (purchase_cents BETWEEN 0 AND 10000000000),
            status TEXT NOT NULL DEFAULT 'in_store'
                CHECK (status IN ('in_store', 'issued', 'quarantined',
                                  'maintenance', 'decommissioned', 'lost')),
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            last_maintained_on TEXT,
            decommissioned_on TEXT,
            decommission_method TEXT
                CHECK (decommission_method IS NULL OR decommission_method IN
                    ('destroyed', 'deactivated', 'surrendered', 'sold_licensed')),
            decommission_certificate TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (kind NOT IN ('blank_pistol', 'blank_revolver', 'blank_rifle',
                                'blank_shotgun') OR calibre <> ''),
            CHECK (acquired_on IS NULL OR proof_due_on IS NULL
                   OR proof_due_on >= acquired_on),
            CHECK (status <> 'decommissioned'
                   OR (decommissioned_on IS NOT NULL
                       AND decommission_method IS NOT NULL
                       AND decommission_certificate <> '')),
            CHECK (status <> 'lost' OR status_note <> '')
        );
        CREATE INDEX idx_stage_weapons_store
            ON stage_weapons (store_id, status);
        CREATE INDEX idx_stage_weapons_status
            ON stage_weapons (status, proof_due_on);
        CREATE INDEX idx_stage_weapons_kind
            ON stage_weapons (kind, status);

        CREATE TABLE blank_lots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            calibre TEXT NOT NULL,
            quantity_received INTEGER NOT NULL
                CHECK (quantity_received BETWEEN 1 AND 1000000),
            written_off INTEGER NOT NULL DEFAULT 0
                CHECK (written_off BETWEEN 0 AND 1000000),
            supplier TEXT NOT NULL DEFAULT '',
            received_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            unit_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (unit_cost_cents BETWEEN 0 AND 10000000000),
            status TEXT NOT NULL DEFAULT 'in_stock'
                CHECK (status IN ('in_stock', 'depleted', 'expired',
                                  'quarantined')),
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (expires_on > received_on),
            CHECK (written_off <= quantity_received),
            CHECK (status <> 'quarantined' OR status_note <> '')
        );
        CREATE INDEX idx_blank_lots_calibre
            ON blank_lots (calibre, status, expires_on);
        CREATE INDEX idx_blank_lots_status
            ON blank_lots (status, expires_on);

        CREATE TABLE weapon_custody (
            id INTEGER PRIMARY KEY,
            weapon_id INTEGER NOT NULL REFERENCES stage_weapons (id),
            holder_id INTEGER NOT NULL REFERENCES people (id),
            armourer_id INTEGER NOT NULL REFERENCES armourers (id),
            production_id INTEGER REFERENCES productions (id),
            performance_id INTEGER REFERENCES performances (id),
            purpose TEXT NOT NULL DEFAULT 'performance'
                CHECK (purpose IN ('performance', 'rehearsal', 'fitting',
                                   'filming', 'other')),
            lot_id INTEGER REFERENCES blank_lots (id),
            blanks_issued INTEGER NOT NULL DEFAULT 0
                CHECK (blanks_issued BETWEEN 0 AND 100000),
            blanks_fired INTEGER NOT NULL DEFAULT 0
                CHECK (blanks_fired BETWEEN 0 AND 100000),
            blanks_returned INTEGER NOT NULL DEFAULT 0
                CHECK (blanks_returned BETWEEN 0 AND 100000),
            blanks_misfired INTEGER NOT NULL DEFAULT 0
                CHECK (blanks_misfired BETWEEN 0 AND 100000),
            issued_at TEXT NOT NULL,
            due_back_at TEXT NOT NULL,
            returned_at TEXT,
            returned_to_armourer_id INTEGER REFERENCES armourers (id),
            condition_out TEXT NOT NULL DEFAULT '',
            condition_in TEXT NOT NULL DEFAULT '',
            discrepancy_note TEXT NOT NULL DEFAULT '',
            late_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (late_minutes >= 0),
            status TEXT NOT NULL DEFAULT 'issued'
                CHECK (status IN ('issued', 'returned', 'lost')),
            issued_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (due_back_at > issued_at),
            CHECK (returned_at IS NULL OR returned_at >= issued_at),
            CHECK (status <> 'returned'
                   OR (returned_at IS NOT NULL
                       AND returned_to_armourer_id IS NOT NULL)),
            CHECK (blanks_fired + blanks_returned + blanks_misfired
                   <= blanks_issued),
            CHECK (lot_id IS NULL OR blanks_issued > 0),
            CHECK (blanks_issued = 0 OR lot_id IS NOT NULL)
        );
        CREATE UNIQUE INDEX idx_weapon_custody_live
            ON weapon_custody (weapon_id) WHERE status = 'issued';
        CREATE INDEX idx_weapon_custody_holder
            ON weapon_custody (holder_id, status, due_back_at);
        CREATE INDEX idx_weapon_custody_due
            ON weapon_custody (status, due_back_at);
        CREATE INDEX idx_weapon_custody_lot
            ON weapon_custody (lot_id, status);
        CREATE INDEX idx_weapon_custody_production
            ON weapon_custody (production_id, issued_at);

        CREATE TABLE weapon_incidents (
            id INTEGER PRIMARY KEY,
            weapon_id INTEGER NOT NULL REFERENCES stage_weapons (id),
            custody_id INTEGER REFERENCES weapon_custody (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('misfire', 'accidental_discharge', 'damage',
                                'discrepancy', 'loss', 'near_miss', 'other')),
            occurred_at TEXT NOT NULL,
            description TEXT NOT NULL,
            reported_by TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'under_investigation', 'closed')),
            decided_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'closed'
                   OR (decided_on IS NOT NULL AND decided_by <> ''
                       AND decision_note <> ''))
        );
        CREATE INDEX idx_weapon_incidents_weapon
            ON weapon_incidents (weapon_id, status, occurred_at);
        CREATE INDEX idx_weapon_incidents_status
            ON weapon_incidents (status, occurred_at);

        CREATE TABLE weapon_maintenance (
            id INTEGER PRIMARY KEY,
            weapon_id INTEGER NOT NULL REFERENCES stage_weapons (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('service', 'repair', 'proof', 'inspection')),
            performed_on TEXT NOT NULL,
            performed_by TEXT NOT NULL,
            outcome TEXT NOT NULL DEFAULT 'returned_to_service'
                CHECK (outcome IN ('returned_to_service', 'quarantined')),
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents BETWEEN 0 AND 10000000000),
            next_due_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (next_due_on IS NULL OR next_due_on > performed_on)
        );
        CREATE INDEX idx_weapon_maintenance_weapon
            ON weapon_maintenance (weapon_id, performed_on);
        """,
    ),
    (
        59,
        """
        CREATE TABLE animal_handlers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            full_name TEXT NOT NULL,
            person_id INTEGER REFERENCES people (id),
            licence_number TEXT NOT NULL UNIQUE,
            licence_kind TEXT NOT NULL DEFAULT 'general'
                CHECK (licence_kind IN ('general', 'equine', 'canine',
                                        'avian', 'exotic', 'livestock',
                                        'other')),
            scope TEXT NOT NULL DEFAULT 'all'
                CHECK (scope IN ('all', 'dog', 'cat', 'horse', 'bird',
                                 'livestock', 'exotic', 'other')),
            issued_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'revoked')),
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (expires_on > issued_on),
            CHECK (status = 'active' OR status_note <> '')
        );
        CREATE INDEX idx_animal_handlers_status
            ON animal_handlers (status, expires_on);

        CREATE TABLE animal_housing (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            capacity INTEGER NOT NULL DEFAULT 4
                CHECK (capacity BETWEEN 1 AND 10000),
            max_weight_grams INTEGER NOT NULL DEFAULT 0
                CHECK (max_weight_grams BETWEEN 0 AND 10000000),
            allowed_categories TEXT NOT NULL DEFAULT 'all',
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'quarantined', 'closed')),
            last_inspected_on TEXT,
            inspection_due_on TEXT,
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'closed'
                   OR (status_on IS NOT NULL AND status_note <> ''))
        );
        CREATE INDEX idx_animal_housing_venue
            ON animal_housing (venue_id, status);

        CREATE TABLE animal_housing_inspections (
            id INTEGER PRIMARY KEY,
            housing_id INTEGER NOT NULL REFERENCES animal_housing (id),
            inspected_on TEXT NOT NULL,
            inspector TEXT NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('pass', 'fail')),
            findings TEXT NOT NULL DEFAULT '',
            next_due_on TEXT,
            CHECK (outcome <> 'fail' OR findings <> ''),
            CHECK (outcome <> 'pass' OR next_due_on IS NOT NULL),
            CHECK (next_due_on IS NULL OR next_due_on > inspected_on)
        );
        CREATE INDEX idx_animal_housing_insp
            ON animal_housing_inspections (housing_id, inspected_on);

        CREATE TABLE stage_animals (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            species TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('dog', 'cat', 'horse', 'bird',
                                    'livestock', 'exotic', 'other')),
            breed TEXT NOT NULL DEFAULT '',
            sex TEXT NOT NULL DEFAULT 'unknown'
                CHECK (sex IN ('female', 'male', 'unknown')),
            born_on TEXT,
            weight_grams INTEGER NOT NULL DEFAULT 0
                CHECK (weight_grams BETWEEN 0 AND 10000000),
            microchip TEXT NOT NULL DEFAULT '',
            licence_number TEXT NOT NULL DEFAULT '',
            owner_name TEXT NOT NULL DEFAULT '',
            agency_name TEXT NOT NULL DEFAULT '',
            primary_handler_id INTEGER REFERENCES animal_handlers (id),
            max_appearances_per_day INTEGER NOT NULL DEFAULT 2
                CHECK (max_appearances_per_day BETWEEN 1 AND 10),
            max_consecutive_days INTEGER NOT NULL DEFAULT 4
                CHECK (max_consecutive_days BETWEEN 1 AND 30),
            min_rest_days INTEGER NOT NULL DEFAULT 1
                CHECK (min_rest_days BETWEEN 0 AND 30),
            min_age_months INTEGER NOT NULL DEFAULT 6
                CHECK (min_age_months BETWEEN 0 AND 120),
            max_age_years INTEGER NOT NULL DEFAULT 0
                CHECK (max_age_years BETWEEN 0 AND 100),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'retired',
                                  'deceased')),
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status NOT IN ('retired', 'deceased')
                   OR (status_on IS NOT NULL AND status_note <> ''))
        );
        CREATE UNIQUE INDEX idx_stage_animals_microchip
            ON stage_animals (microchip) WHERE microchip <> '';
        CREATE INDEX idx_stage_animals_status
            ON stage_animals (status, category);

        CREATE TABLE animal_vet_checks (
            id INTEGER PRIMARY KEY,
            animal_id INTEGER NOT NULL REFERENCES stage_animals (id),
            kind TEXT NOT NULL DEFAULT 'fitness'
                CHECK (kind IN ('fitness', 'annual', 'vaccination',
                                'dental', 'pre_tour', 'post_incident',
                                'other')),
            checked_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            vet_name TEXT NOT NULL,
            outcome TEXT NOT NULL
                CHECK (outcome IN ('fit', 'fit_with_conditions', 'unfit')),
            conditions TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents BETWEEN 0 AND 10000000000),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (expires_on > checked_on),
            CHECK (outcome <> 'fit_with_conditions' OR conditions <> '')
        );
        CREATE INDEX idx_animal_vet_checks_animal
            ON animal_vet_checks (animal_id, checked_on);

        CREATE TABLE animal_placements (
            id INTEGER PRIMARY KEY,
            animal_id INTEGER NOT NULL REFERENCES stage_animals (id),
            housing_id INTEGER NOT NULL REFERENCES animal_housing (id),
            from_on TEXT NOT NULL,
            to_on TEXT,
            note TEXT NOT NULL DEFAULT '',
            CHECK (to_on IS NULL OR to_on >= from_on)
        );
        CREATE UNIQUE INDEX idx_animal_placements_open
            ON animal_placements (animal_id) WHERE to_on IS NULL;
        CREATE INDEX idx_animal_placements_housing
            ON animal_placements (housing_id, to_on);
        CREATE INDEX idx_animal_placements_animal
            ON animal_placements (animal_id, from_on);

        CREATE TABLE animal_engagements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            animal_id INTEGER NOT NULL REFERENCES stage_animals (id),
            production_id INTEGER NOT NULL REFERENCES productions (id),
            handler_id INTEGER NOT NULL REFERENCES animal_handlers (id),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (fee_cents BETWEEN 0 AND 10000000000),
            rehearsal_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (rehearsal_fee_cents BETWEEN 0 AND 10000000000),
            cancel_fee_bp INTEGER NOT NULL DEFAULT 5000
                CHECK (cancel_fee_bp BETWEEN 0 AND 10000),
            contracted_appearances INTEGER NOT NULL DEFAULT 0
                CHECK (contracted_appearances BETWEEN 0 AND 100000),
            exclusive INTEGER NOT NULL DEFAULT 0
                CHECK (exclusive IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'active', 'completed',
                                  'cancelled')),
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on),
            CHECK (status <> 'cancelled' OR status_note <> '')
        );
        CREATE INDEX idx_animal_engagements_animal
            ON animal_engagements (animal_id, status, starts_on);
        CREATE INDEX idx_animal_engagements_production
            ON animal_engagements (production_id, status);

        CREATE TABLE animal_appearances (
            id INTEGER PRIMARY KEY,
            engagement_id INTEGER NOT NULL
                REFERENCES animal_engagements (id),
            animal_id INTEGER NOT NULL REFERENCES stage_animals (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            handler_id INTEGER NOT NULL REFERENCES animal_handlers (id),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'signed_off', 'performed',
                                  'refused', 'no_show', 'cancelled')),
            fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (fee_cents BETWEEN 0 AND 10000000000),
            fee_due_cents INTEGER NOT NULL DEFAULT 0
                CHECK (fee_due_cents BETWEEN 0 AND 10000000000),
            scene_note TEXT NOT NULL DEFAULT '',
            signed_off_at TEXT,
            signed_off_by_handler_id INTEGER
                REFERENCES animal_handlers (id),
            performed_at TEXT,
            decided_at TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'signed_off'
                   OR (signed_off_at IS NOT NULL
                       AND signed_off_by_handler_id IS NOT NULL)),
            CHECK (status <> 'performed' OR performed_at IS NOT NULL),
            CHECK (status NOT IN ('refused', 'no_show', 'cancelled')
                   OR decision_note <> '')
        );
        CREATE UNIQUE INDEX idx_animal_appearances_live
            ON animal_appearances (animal_id, performance_id)
            WHERE status IN ('scheduled', 'signed_off', 'performed');
        CREATE INDEX idx_animal_appearances_animal
            ON animal_appearances (animal_id, status);
        CREATE INDEX idx_animal_appearances_engagement
            ON animal_appearances (engagement_id, status);
        CREATE INDEX idx_animal_appearances_handler
            ON animal_appearances (handler_id, status);

        CREATE TABLE animal_signoffs (
            id INTEGER PRIMARY KEY,
            appearance_id INTEGER NOT NULL
                REFERENCES animal_appearances (id),
            handler_id INTEGER NOT NULL REFERENCES animal_handlers (id),
            checked_at TEXT NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('pass', 'fail')),
            fed INTEGER NOT NULL DEFAULT 0 CHECK (fed IN (0, 1)),
            watered INTEGER NOT NULL DEFAULT 0 CHECK (watered IN (0, 1)),
            rested INTEGER NOT NULL DEFAULT 0 CHECK (rested IN (0, 1)),
            equipment_ok INTEGER NOT NULL DEFAULT 0
                CHECK (equipment_ok IN (0, 1)),
            conditions_acknowledged INTEGER NOT NULL DEFAULT 0
                CHECK (conditions_acknowledged IN (0, 1)),
            note TEXT NOT NULL DEFAULT '',
            CHECK (outcome <> 'pass'
                   OR (fed = 1 AND watered = 1 AND rested = 1
                       AND equipment_ok = 1))
        );
        CREATE INDEX idx_animal_signoffs_appearance
            ON animal_signoffs (appearance_id, checked_at);

        CREATE TABLE animal_incidents (
            id INTEGER PRIMARY KEY,
            animal_id INTEGER NOT NULL REFERENCES stage_animals (id),
            appearance_id INTEGER REFERENCES animal_appearances (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('escape', 'injury', 'refusal',
                                'audience_contact', 'illness',
                                'aggression', 'other')),
            severity TEXT NOT NULL DEFAULT 'minor'
                CHECK (severity IN ('minor', 'major', 'critical')),
            occurred_at TEXT NOT NULL,
            description TEXT NOT NULL,
            reported_by TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'under_investigation',
                                  'closed')),
            decided_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            cleared_by TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'closed'
                   OR (decided_on IS NOT NULL AND decided_by <> ''
                       AND decision_note <> '' AND cleared_by <> ''))
        );
        CREATE INDEX idx_animal_incidents_animal
            ON animal_incidents (animal_id, status, occurred_at);
        CREATE INDEX idx_animal_incidents_status
            ON animal_incidents (status, occurred_at);

        CREATE TABLE animal_transports (
            id INTEGER PRIMARY KEY,
            animal_id INTEGER NOT NULL REFERENCES stage_animals (id),
            handler_id INTEGER NOT NULL REFERENCES animal_handlers (id),
            from_housing_id INTEGER REFERENCES animal_housing (id),
            to_housing_id INTEGER REFERENCES animal_housing (id),
            to_venue_id INTEGER REFERENCES venues (id),
            depart_at TEXT NOT NULL,
            arrive_at TEXT NOT NULL,
            actual_depart_at TEXT,
            actual_arrive_at TEXT,
            vehicle TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'in_transit', 'arrived',
                                  'cancelled')),
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents BETWEEN 0 AND 10000000000),
            note TEXT NOT NULL DEFAULT '',
            CHECK (arrive_at > depart_at),
            CHECK (to_housing_id IS NOT NULL OR to_venue_id IS NOT NULL),
            CHECK (status <> 'arrived' OR actual_arrive_at IS NOT NULL),
            CHECK (actual_arrive_at IS NULL OR actual_depart_at IS NOT NULL)
        );
        CREATE INDEX idx_animal_transports_animal
            ON animal_transports (animal_id, status, depart_at);
        CREATE INDEX idx_animal_transports_handler
            ON animal_transports (handler_id, status, depart_at);
        """,
    ),
    (
        60,
        """
        CREATE TABLE weather_sources (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            kind TEXT NOT NULL DEFAULT 'station'
                CHECK (kind IN ('station', 'forecast_service',
                                'lightning_detector', 'manual', 'other')),
            provider TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'retired')),
            last_checked_at TEXT,
            status_on TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'retired'
                   OR (status_on IS NOT NULL AND status_note <> ''))
        );
        CREATE INDEX idx_weather_sources_venue
            ON weather_sources (venue_id, status);

        CREATE TABLE weather_source_checks (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES weather_sources (id),
            checked_at TEXT NOT NULL,
            checked_by TEXT NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('pass', 'fail')),
            findings TEXT NOT NULL DEFAULT '',
            CHECK (outcome <> 'fail' OR findings <> '')
        );
        CREATE INDEX idx_weather_source_checks_source
            ON weather_source_checks (source_id, checked_at);

        CREATE TABLE weather_forecasts (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES weather_sources (id),
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            issued_at TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_to TEXT NOT NULL,
            condition TEXT NOT NULL DEFAULT 'cloudy'
                CHECK (condition IN ('clear', 'cloudy', 'rain', 'storm',
                                     'snow', 'fog', 'heat', 'other')),
            wind_kph_x10 INTEGER NOT NULL DEFAULT 0
                CHECK (wind_kph_x10 BETWEEN 0 AND 2000),
            gust_kph_x10 INTEGER NOT NULL DEFAULT 0
                CHECK (gust_kph_x10 BETWEEN 0 AND 3000),
            rain_probability_bp INTEGER NOT NULL DEFAULT 0
                CHECK (rain_probability_bp BETWEEN 0 AND 10000),
            rain_mm_x10 INTEGER NOT NULL DEFAULT 0
                CHECK (rain_mm_x10 BETWEEN 0 AND 2000),
            temp_min_c_x10 INTEGER NOT NULL DEFAULT 150
                CHECK (temp_min_c_x10 BETWEEN -600 AND 600),
            temp_max_c_x10 INTEGER NOT NULL DEFAULT 250
                CHECK (temp_max_c_x10 BETWEEN -600 AND 600),
            lightning_km_x10 INTEGER
                CHECK (lightning_km_x10 IS NULL
                       OR lightning_km_x10 BETWEEN 0 AND 1000),
            aqi INTEGER CHECK (aqi IS NULL OR aqi BETWEEN 0 AND 1000),
            summary TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'current'
                CHECK (status IN ('current', 'superseded')),
            superseded_by_id INTEGER
                REFERENCES weather_forecasts (id) DEFERRABLE INITIALLY DEFERRED,
            recorded_by TEXT NOT NULL,
            CHECK (valid_to > valid_from),
            CHECK (issued_at <= valid_to),
            CHECK (gust_kph_x10 >= wind_kph_x10),
            CHECK (temp_max_c_x10 >= temp_min_c_x10),
            CHECK (status <> 'superseded' OR superseded_by_id IS NOT NULL)
        );
        CREATE INDEX idx_weather_forecasts_venue
            ON weather_forecasts (venue_id, status, valid_from, valid_to);
        CREATE INDEX idx_weather_forecasts_source
            ON weather_forecasts (source_id, valid_from, issued_at);

        CREATE TABLE weather_observations (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES weather_sources (id),
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            observed_at TEXT NOT NULL,
            condition TEXT NOT NULL DEFAULT 'cloudy'
                CHECK (condition IN ('clear', 'cloudy', 'rain', 'storm',
                                     'snow', 'fog', 'heat', 'other')),
            wind_kph_x10 INTEGER NOT NULL DEFAULT 0
                CHECK (wind_kph_x10 BETWEEN 0 AND 2000),
            gust_kph_x10 INTEGER NOT NULL DEFAULT 0
                CHECK (gust_kph_x10 BETWEEN 0 AND 3000),
            rain_mm_x10 INTEGER NOT NULL DEFAULT 0
                CHECK (rain_mm_x10 BETWEEN 0 AND 2000),
            temp_c_x10 INTEGER NOT NULL DEFAULT 200
                CHECK (temp_c_x10 BETWEEN -600 AND 600),
            lightning_km_x10 INTEGER
                CHECK (lightning_km_x10 IS NULL
                       OR lightning_km_x10 BETWEEN 0 AND 1000),
            aqi INTEGER CHECK (aqi IS NULL OR aqi BETWEEN 0 AND 1000),
            note TEXT NOT NULL DEFAULT '',
            recorded_by TEXT NOT NULL,
            CHECK (gust_kph_x10 >= wind_kph_x10),
            UNIQUE (source_id, observed_at)
        );
        CREATE INDEX idx_weather_observations_venue
            ON weather_observations (venue_id, observed_at);

        CREATE TABLE weather_limits (
            id INTEGER PRIMARY KEY,
            stage_id INTEGER REFERENCES stages (id),
            production_id INTEGER REFERENCES productions (id),
            max_wind_kph_x10 INTEGER NOT NULL DEFAULT 400
                CHECK (max_wind_kph_x10 BETWEEN 1 AND 2000),
            max_gust_kph_x10 INTEGER NOT NULL DEFAULT 600
                CHECK (max_gust_kph_x10 BETWEEN 1 AND 3000),
            max_rain_probability_bp INTEGER NOT NULL DEFAULT 7000
                CHECK (max_rain_probability_bp BETWEEN 0 AND 10000),
            max_rain_mm_x10 INTEGER NOT NULL DEFAULT 50
                CHECK (max_rain_mm_x10 BETWEEN 0 AND 2000),
            lightning_radius_km_x10 INTEGER NOT NULL DEFAULT 100
                CHECK (lightning_radius_km_x10 BETWEEN 1 AND 1000),
            min_temp_c_x10 INTEGER NOT NULL DEFAULT 50
                CHECK (min_temp_c_x10 BETWEEN -600 AND 600),
            max_temp_c_x10 INTEGER NOT NULL DEFAULT 350
                CHECK (max_temp_c_x10 BETWEEN -600 AND 600),
            max_aqi INTEGER NOT NULL DEFAULT 150
                CHECK (max_aqi BETWEEN 1 AND 1000),
            amber_fraction_bp INTEGER NOT NULL DEFAULT 8000
                CHECK (amber_fraction_bp BETWEEN 1000 AND 10000),
            clear_period_minutes INTEGER NOT NULL DEFAULT 30
                CHECK (clear_period_minutes BETWEEN 5 AND 240),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (stage_id IS NOT NULL OR production_id IS NOT NULL),
            CHECK (max_gust_kph_x10 >= max_wind_kph_x10),
            CHECK (max_temp_c_x10 > min_temp_c_x10)
        );
        CREATE UNIQUE INDEX idx_weather_limits_stage
            ON weather_limits (stage_id)
            WHERE production_id IS NULL AND stage_id IS NOT NULL;
        CREATE UNIQUE INDEX idx_weather_limits_production
            ON weather_limits (production_id)
            WHERE stage_id IS NULL AND production_id IS NOT NULL;
        CREATE UNIQUE INDEX idx_weather_limits_both
            ON weather_limits (stage_id, production_id)
            WHERE stage_id IS NOT NULL AND production_id IS NOT NULL;

        CREATE TABLE weather_assessments (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            forecast_id INTEGER REFERENCES weather_forecasts (id),
            observation_id INTEGER REFERENCES weather_observations (id),
            assessed_at TEXT NOT NULL,
            assessed_by TEXT NOT NULL,
            level TEXT NOT NULL CHECK (level IN ('green', 'amber', 'red')),
            reasons TEXT NOT NULL DEFAULT '[]',
            limits_snapshot TEXT NOT NULL DEFAULT '{}',
            lightning_within_radius INTEGER NOT NULL DEFAULT 0
                CHECK (lightning_within_radius IN (0, 1))
        );
        CREATE INDEX idx_weather_assessments_performance
            ON weather_assessments (performance_id, assessed_at);

        CREATE TABLE weather_decisions (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            assessment_id INTEGER REFERENCES weather_assessments (id),
            decided_at TEXT NOT NULL,
            decision TEXT NOT NULL
                CHECK (decision IN ('proceed', 'delay', 'interval_extension',
                                    'postpone', 'cancel', 'move_indoors',
                                    'reschedule')),
            decider TEXT NOT NULL,
            rationale TEXT NOT NULL,
            delay_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (delay_minutes BETWEEN 0 AND 1440),
            new_starts_at TEXT,
            target_stage_id INTEGER REFERENCES stages (id),
            override_by TEXT NOT NULL DEFAULT '',
            override_reason TEXT NOT NULL DEFAULT '',
            refund_exposure_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_exposure_cents BETWEEN 0 AND 10000000000),
            refunded_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refunded_cents BETWEEN 0 AND 10000000000),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'superseded')),
            CHECK (decision NOT IN ('delay', 'interval_extension')
                   OR delay_minutes BETWEEN 5 AND 240),
            CHECK (decision <> 'move_indoors' OR target_stage_id IS NOT NULL),
            CHECK ((override_by = '') = (override_reason = ''))
        );
        CREATE INDEX idx_weather_decisions_performance
            ON weather_decisions (performance_id, decided_at);
        CREATE UNIQUE INDEX idx_weather_decisions_active
            ON weather_decisions (performance_id) WHERE status = 'active';

        CREATE TABLE weather_holds (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            started_at TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'lightning'
                CHECK (kind IN ('lightning', 'wind', 'rain', 'other')),
            detail TEXT NOT NULL,
            started_by TEXT NOT NULL,
            automatic INTEGER NOT NULL DEFAULT 0
                CHECK (automatic IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'cleared')),
            cleared_at TEXT,
            cleared_by TEXT NOT NULL DEFAULT '',
            clear_note TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'cleared'
                   OR (cleared_at IS NOT NULL AND cleared_by <> ''
                       AND clear_note <> '')),
            CHECK (cleared_at IS NULL OR cleared_at >= started_at)
        );
        CREATE UNIQUE INDEX idx_weather_holds_active
            ON weather_holds (performance_id) WHERE status = 'active';
        CREATE INDEX idx_weather_holds_performance
            ON weather_holds (performance_id, started_at);

        CREATE TABLE weather_comm_tasks (
            id INTEGER PRIMARY KEY,
            decision_id INTEGER NOT NULL REFERENCES weather_decisions (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            channel TEXT NOT NULL
                CHECK (channel IN ('email', 'sms', 'website', 'social',
                                   'venue_signage', 'box_office_phone',
                                   'press')),
            due_at TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            audience_count INTEGER NOT NULL DEFAULT 0
                CHECK (audience_count >= 0),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'done', 'waived')),
            completed_at TEXT,
            completed_by TEXT NOT NULL DEFAULT '',
            completion_note TEXT NOT NULL DEFAULT '',
            CHECK (status = 'pending'
                   OR (completed_at IS NOT NULL AND completed_by <> ''
                       AND completion_note <> '')),
            UNIQUE (decision_id, channel)
        );
        CREATE INDEX idx_weather_comm_tasks_status
            ON weather_comm_tasks (status, due_at);
        CREATE INDEX idx_weather_comm_tasks_performance
            ON weather_comm_tasks (performance_id, status);

        CREATE TABLE weather_reschedule_proposals (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            proposed_starts_at TEXT NOT NULL,
            generated_at TEXT NOT NULL,
            generated_by TEXT NOT NULL,
            rank INTEGER NOT NULL DEFAULT 1 CHECK (rank BETWEEN 1 AND 100),
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'accepted', 'rejected',
                                  'superseded')),
            decided_at TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (status = 'proposed' OR status = 'superseded'
                   OR (decided_at IS NOT NULL AND decided_by <> ''
                       AND decision_note <> ''))
        );
        CREATE INDEX idx_weather_proposals_performance
            ON weather_reschedule_proposals (performance_id, status, rank);
        """,
    ),
    (
        61,
        """
        CREATE TABLE surtitle_scripts (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            code TEXT NOT NULL,
            language TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'surtitle'
                CHECK (kind IN ('surtitle', 'caption')),
            title TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'archived')),
            UNIQUE (production_id, code),
            UNIQUE (production_id, language, kind)
        );
        CREATE INDEX idx_surtitle_scripts_production
            ON surtitle_scripts (production_id, status);

        CREATE TABLE surtitle_revisions (
            id INTEGER PRIMARY KEY,
            script_id INTEGER NOT NULL REFERENCES surtitle_scripts (id),
            revision_number INTEGER NOT NULL CHECK (revision_number >= 1),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'in_review', 'approved',
                                  'locked', 'superseded')),
            notes TEXT NOT NULL DEFAULT '',
            reviewer_id INTEGER REFERENCES people (id),
            submitted_on TEXT,
            approved_on TEXT,
            locked_on TEXT,
            UNIQUE (script_id, revision_number)
        );
        CREATE INDEX idx_surtitle_revisions_script
            ON surtitle_revisions (script_id, status);

        CREATE TABLE surtitle_cues (
            id INTEGER PRIMARY KEY,
            revision_id INTEGER NOT NULL REFERENCES surtitle_revisions (id),
            sequence INTEGER NOT NULL CHECK (sequence >= 1),
            act_number INTEGER CHECK (act_number IS NULL OR act_number >= 1),
            scene_number INTEGER
                CHECK (scene_number IS NULL OR scene_number >= 1),
            offset_seconds INTEGER NOT NULL DEFAULT 0
                CHECK (offset_seconds >= 0),
            duration_seconds INTEGER NOT NULL DEFAULT 4
                CHECK (duration_seconds BETWEEN 1 AND 120),
            speaker TEXT NOT NULL DEFAULT '',
            text TEXT NOT NULL,
            UNIQUE (revision_id, sequence)
        );
        CREATE INDEX idx_surtitle_cues_revision
            ON surtitle_cues (revision_id, sequence);

        CREATE TABLE surtitle_translations (
            id INTEGER PRIMARY KEY,
            revision_id INTEGER NOT NULL REFERENCES surtitle_revisions (id),
            translator_id INTEGER NOT NULL REFERENCES people (id),
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            deadline_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'assigned'
                CHECK (status IN ('assigned', 'delivered', 'accepted',
                                  'cancelled')),
            delivered_on TEXT,
            accepted_by_id INTEGER REFERENCES people (id),
            CHECK (status NOT IN ('delivered', 'accepted')
                   OR delivered_on IS NOT NULL),
            CHECK (status <> 'accepted' OR accepted_by_id IS NOT NULL)
        );
        CREATE INDEX idx_surtitle_translations_revision
            ON surtitle_translations (revision_id, status);
        CREATE UNIQUE INDEX idx_surtitle_translations_live
            ON surtitle_translations (revision_id)
            WHERE status IN ('assigned', 'delivered');

        CREATE TABLE surtitle_boards (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            stage_id INTEGER REFERENCES stages (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'led'
                CHECK (kind IN ('led', 'projector', 'tablet', 'other')),
            lines INTEGER NOT NULL DEFAULT 2 CHECK (lines BETWEEN 1 AND 8),
            chars_per_line INTEGER NOT NULL DEFAULT 42
                CHECK (chars_per_line BETWEEN 10 AND 200),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'retired')),
            UNIQUE (venue_id, code)
        );
        CREATE INDEX idx_surtitle_boards_venue
            ON surtitle_boards (venue_id, status);

        CREATE TABLE surtitle_assignments (
            id INTEGER PRIMARY KEY,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            script_id INTEGER NOT NULL REFERENCES surtitle_scripts (id),
            revision_id INTEGER NOT NULL REFERENCES surtitle_revisions (id),
            board_id INTEGER NOT NULL REFERENCES surtitle_boards (id),
            operator_id INTEGER NOT NULL REFERENCES people (id),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'cancelled')),
            cancel_reason TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'cancelled' OR cancel_reason <> '')
        );
        CREATE INDEX idx_surtitle_assignments_performance
            ON surtitle_assignments (performance_id, status);
        CREATE INDEX idx_surtitle_assignments_operator
            ON surtitle_assignments (operator_id, status);
        CREATE INDEX idx_surtitle_assignments_board
            ON surtitle_assignments (board_id, status);

        CREATE TABLE surtitle_runs (
            id INTEGER PRIMARY KEY,
            assignment_id INTEGER NOT NULL UNIQUE
                REFERENCES surtitle_assignments (id),
            started_at TEXT NOT NULL,
            ended_at TEXT,
            cues_advanced INTEGER NOT NULL DEFAULT 0
                CHECK (cues_advanced >= 0),
            status TEXT NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'completed', 'abandoned')),
            finish_note TEXT NOT NULL DEFAULT '',
            CHECK (ended_at IS NULL OR ended_at >= started_at),
            CHECK (status = 'running' OR ended_at IS NOT NULL)
        );

        CREATE TABLE surtitle_incidents (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES surtitle_runs (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('missed_cue', 'freeze', 'wrong_language',
                                'board_failure', 'late_start', 'other')),
            severity TEXT NOT NULL DEFAULT 'minor'
                CHECK (severity IN ('minor', 'major', 'show_stopper')),
            at_offset_seconds INTEGER NOT NULL DEFAULT 0
                CHECK (at_offset_seconds >= 0),
            detail TEXT NOT NULL,
            resolved INTEGER NOT NULL DEFAULT 0 CHECK (resolved IN (0, 1))
        );
        CREATE INDEX idx_surtitle_incidents_run
            ON surtitle_incidents (run_id, severity);
        """,
    ),
    (
        62,
        """
        CREATE TABLE cloakroom_points (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            capacity_items INTEGER NOT NULL CHECK (capacity_items >= 1),
            safe_capacity INTEGER NOT NULL DEFAULT 0
                CHECK (safe_capacity >= 0),
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            valuables_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (valuables_fee_cents >= 0),
            lost_ticket_surcharge_cents INTEGER NOT NULL DEFAULT 0
                CHECK (lost_ticket_surcharge_cents >= 0),
            storage_fee_cents_per_day INTEGER NOT NULL DEFAULT 0
                CHECK (storage_fee_cents_per_day >= 0),
            storage_cap_cents INTEGER NOT NULL DEFAULT 0
                CHECK (storage_cap_cents >= 0),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            UNIQUE (venue_id, code),
            CHECK (safe_capacity <= capacity_items),
            CHECK (storage_fee_cents_per_day = 0 OR storage_cap_cents > 0)
        );
        CREATE INDEX idx_cloakroom_points_venue
            ON cloakroom_points (venue_id, status);

        CREATE TABLE cloakroom_deposits (
            id INTEGER PRIMARY KEY,
            point_id INTEGER NOT NULL REFERENCES cloakroom_points (id),
            ticket_code TEXT NOT NULL,
            performance_id INTEGER REFERENCES performances (id),
            category TEXT NOT NULL
                CHECK (category IN ('coat', 'bag', 'umbrella', 'valuables',
                                    'other')),
            item_count INTEGER NOT NULL DEFAULT 1
                CHECK (item_count BETWEEN 1 AND 100),
            owner_name TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            surcharge_cents INTEGER NOT NULL DEFAULT 0
                CHECK (surcharge_cents >= 0),
            storage_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (storage_fee_cents >= 0),
            status TEXT NOT NULL DEFAULT 'deposited'
                CHECK (status IN ('deposited', 'lost_ticket_claim',
                                  'uncollected', 'collected')),
            deposited_at TEXT NOT NULL,
            taken_by TEXT NOT NULL,
            collected_at TEXT,
            id_check_note TEXT NOT NULL DEFAULT '',
            claim_claimant TEXT NOT NULL DEFAULT '',
            claim_description TEXT NOT NULL DEFAULT '',
            claim_taken_by TEXT NOT NULL DEFAULT '',
            claim_approved_by TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'collected' OR collected_at IS NOT NULL),
            CHECK (collected_at IS NULL OR collected_at >= deposited_at)
        );
        CREATE INDEX idx_cloakroom_deposits_point
            ON cloakroom_deposits (point_id, status);
        CREATE UNIQUE INDEX idx_cloakroom_deposits_open_ticket
            ON cloakroom_deposits (point_id, ticket_code)
            WHERE status IN ('deposited', 'lost_ticket_claim', 'uncollected');

        CREATE TABLE lost_property_items (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            stage_id INTEGER REFERENCES stages (id),
            performance_id INTEGER REFERENCES performances (id),
            code TEXT NOT NULL UNIQUE,
            category TEXT NOT NULL
                CHECK (category IN ('clothing', 'bag', 'umbrella',
                                    'electronics', 'jewellery', 'cash',
                                    'documents', 'perishable', 'other')),
            description TEXT NOT NULL,
            found_on TEXT NOT NULL,
            finder_name TEXT NOT NULL DEFAULT '',
            cash_cents INTEGER NOT NULL DEFAULT 0 CHECK (cash_cents >= 0),
            cash_verified_by TEXT NOT NULL DEFAULT '',
            retention_until TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'stored'
                CHECK (status IN ('stored', 'claimed', 'disposed', 'donated')),
            disposal_method TEXT NOT NULL DEFAULT ''
                CHECK (disposal_method IN ('', 'donate', 'auction', 'destroy',
                                           'return_to_authority')),
            disposal_approver TEXT NOT NULL DEFAULT '',
            disposed_on TEXT,
            proceeds_cents INTEGER NOT NULL DEFAULT 0
                CHECK (proceeds_cents >= 0),
            CHECK (category <> 'cash'
                   OR (cash_cents > 0 AND cash_verified_by <> '')),
            CHECK (category = 'cash' OR cash_cents = 0),
            CHECK (status NOT IN ('disposed', 'donated')
                   OR (disposal_method <> '' AND disposal_approver <> ''
                       AND disposed_on IS NOT NULL)),
            CHECK (retention_until >= found_on)
        );
        CREATE INDEX idx_lost_property_status
            ON lost_property_items (status, retention_until);
        CREATE INDEX idx_lost_property_venue
            ON lost_property_items (venue_id, status);

        CREATE TABLE lost_property_claims (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES lost_property_items (id),
            claimant_name TEXT NOT NULL,
            proof_description TEXT NOT NULL,
            id_reference TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected',
                                  'released')),
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT,
            released_on TEXT,
            cash_released_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cash_released_cents >= 0),
            CHECK (status = 'pending'
                   OR (decided_by <> '' AND decided_on IS NOT NULL)),
            CHECK (status <> 'released' OR released_on IS NOT NULL)
        );
        CREATE INDEX idx_lost_property_claims_item
            ON lost_property_claims (item_id, status);
        CREATE UNIQUE INDEX idx_lost_property_claims_live
            ON lost_property_claims (item_id)
            WHERE status IN ('pending', 'approved');
        """,
    ),
    (
        63,
        """
        CREATE TABLE wig_pieces (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL
                CHECK (kind IN ('wig', 'hairpiece', 'facial_hair', 'prosthetic')),
            name TEXT NOT NULL,
            base_material TEXT NOT NULL
                CHECK (base_material IN ('human_hair', 'synthetic', 'blend',
                                         'foam_latex', 'silicone')),
            colour TEXT NOT NULL DEFAULT '',
            lace_type TEXT NOT NULL DEFAULT '',
            production_id INTEGER REFERENCES productions (id),
            purchase_cents INTEGER NOT NULL DEFAULT 0 CHECK (purchase_cents >= 0),
            hire_fee_cents_per_week INTEGER NOT NULL DEFAULT 0
                CHECK (hire_fee_cents_per_week >= 0),
            acquired_on TEXT NOT NULL,
            lifespan_uses INTEGER NOT NULL DEFAULT 100 CHECK (lifespan_uses >= 1),
            uses_count INTEGER NOT NULL DEFAULT 0 CHECK (uses_count >= 0),
            cleaning_interval_uses INTEGER NOT NULL DEFAULT 8
                CHECK (cleaning_interval_uses >= 1),
            uses_since_clean INTEGER NOT NULL DEFAULT 0 CHECK (uses_since_clean >= 0),
            last_cleaned_on TEXT,
            status TEXT NOT NULL DEFAULT 'in_stock'
                CHECK (status IN ('in_stock', 'fitting', 'assigned', 'in_use',
                                  'cleaning', 'repair', 'retired')),
            CHECK (cleaning_interval_uses <= lifespan_uses)
        );
        CREATE INDEX idx_wig_pieces_status ON wig_pieces (status, kind);

        CREATE TABLE wig_assignments (
            id INTEGER PRIMARY KEY,
            piece_id INTEGER NOT NULL REFERENCES wig_pieces (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            production_id INTEGER NOT NULL REFERENCES productions (id),
            role_name TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'reserved'
                CHECK (status IN ('reserved', 'fitted', 'active', 'returned',
                                  'cancelled')),
            fitted_on TEXT,
            head_circumference_mm INTEGER
                CHECK (head_circumference_mm IS NULL
                       OR head_circumference_mm BETWEEN 300 AND 800),
            fit_notes TEXT NOT NULL DEFAULT '',
            returned_on TEXT,
            uses_recorded INTEGER NOT NULL DEFAULT 0 CHECK (uses_recorded >= 0),
            hire_fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (hire_fee_cents >= 0),
            condition_note TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on),
            CHECK (status NOT IN ('fitted', 'active') OR fitted_on IS NOT NULL),
            CHECK (status <> 'returned' OR returned_on IS NOT NULL)
        );
        CREATE INDEX idx_wig_assignments_piece
            ON wig_assignments (piece_id, status, starts_on);
        CREATE INDEX idx_wig_assignments_person
            ON wig_assignments (person_id, production_id, status);

        CREATE TABLE makeup_designs (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            role_name TEXT NOT NULL,
            designer TEXT NOT NULL,
            application_minutes INTEGER NOT NULL CHECK (application_minutes >= 1),
            removal_minutes INTEGER NOT NULL DEFAULT 10 CHECK (removal_minutes >= 0),
            allergen_notes TEXT NOT NULL DEFAULT '',
            products TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved', 'archived')),
            approved_by TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'approved' OR approved_by <> '')
        );
        CREATE INDEX idx_makeup_designs_production
            ON makeup_designs (production_id, status);

        CREATE TABLE makeup_stock (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            product TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('foundation', 'powder', 'paint', 'adhesive',
                                    'remover', 'prosthetic_supply', 'hair_product',
                                    'tool', 'other')),
            quantity_units INTEGER NOT NULL DEFAULT 0 CHECK (quantity_units >= 0),
            unit_cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (unit_cost_cents >= 0),
            reorder_level INTEGER NOT NULL DEFAULT 0 CHECK (reorder_level >= 0),
            expiry_on TEXT,
            requires_patch_test INTEGER NOT NULL DEFAULT 0
                CHECK (requires_patch_test IN (0, 1)),
            allergen_flags TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_makeup_stock_category ON makeup_stock (category);

        CREATE TABLE makeup_patch_tests (
            id INTEGER PRIMARY KEY,
            stock_id INTEGER NOT NULL REFERENCES makeup_stock (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            tested_on TEXT NOT NULL,
            result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
            tested_by TEXT NOT NULL,
            valid_until TEXT NOT NULL,
            CHECK (valid_until >= tested_on)
        );
        CREATE INDEX idx_makeup_patch_person
            ON makeup_patch_tests (person_id, stock_id, tested_on);

        CREATE TABLE makeup_movements (
            id INTEGER PRIMARY KEY,
            stock_id INTEGER NOT NULL REFERENCES makeup_stock (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('restock', 'issue', 'return', 'waste')),
            units INTEGER NOT NULL CHECK (units >= 1),
            moved_on TEXT NOT NULL,
            person_id INTEGER REFERENCES people (id),
            production_id INTEGER REFERENCES productions (id),
            value_cents INTEGER NOT NULL DEFAULT 0 CHECK (value_cents >= 0),
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_makeup_movements_stock
            ON makeup_movements (stock_id, moved_on);

        CREATE TABLE wig_care_jobs (
            id INTEGER PRIMARY KEY,
            piece_id INTEGER NOT NULL REFERENCES wig_pieces (id),
            kind TEXT NOT NULL CHECK (kind IN ('clean', 'restyle', 'repair')),
            due_on TEXT NOT NULL,
            vendor TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'done', 'cancelled')),
            done_on TEXT,
            CHECK (status <> 'done' OR done_on IS NOT NULL)
        );
        CREATE INDEX idx_wig_care_piece ON wig_care_jobs (piece_id, status, due_on);
        """,
    ),
    (
        64,
        """
        CREATE TABLE merch_products (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('programme', 'apparel', 'poster', 'recording',
                                    'book', 'souvenir', 'other')),
            production_id INTEGER REFERENCES productions (id),
            family_code TEXT NOT NULL DEFAULT '',
            variant TEXT NOT NULL DEFAULT '',
            price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            royalty_bp INTEGER NOT NULL DEFAULT 0
                CHECK (royalty_bp BETWEEN 0 AND 10000),
            tax_bp INTEGER NOT NULL DEFAULT 0 CHECK (tax_bp BETWEEN 0 AND 10000),
            reorder_level INTEGER NOT NULL DEFAULT 0 CHECK (reorder_level >= 0),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'on_sale', 'withdrawn', 'discontinued'))
        );
        CREATE INDEX idx_merch_products_status ON merch_products (status, category);

        CREATE TABLE merch_stalls (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            float_cents INTEGER NOT NULL DEFAULT 0 CHECK (float_cents >= 0),
            status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
            UNIQUE (venue_id, code)
        );

        CREATE TABLE merch_stock (
            stall_id INTEGER NOT NULL REFERENCES merch_stalls (id),
            product_id INTEGER NOT NULL REFERENCES merch_products (id),
            units INTEGER NOT NULL DEFAULT 0 CHECK (units >= 0),
            PRIMARY KEY (stall_id, product_id)
        );

        CREATE TABLE merch_sales (
            id INTEGER PRIMARY KEY,
            stall_id INTEGER NOT NULL REFERENCES merch_stalls (id),
            performance_id INTEGER REFERENCES performances (id),
            sold_at TEXT NOT NULL,
            seller TEXT NOT NULL,
            payment_method TEXT NOT NULL
                CHECK (payment_method IN ('cash', 'card', 'comp')),
            total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
            tendered_cents INTEGER NOT NULL DEFAULT 0 CHECK (tendered_cents >= 0),
            change_cents INTEGER NOT NULL DEFAULT 0 CHECK (change_cents >= 0),
            comp_reason TEXT NOT NULL DEFAULT '',
            comp_authoriser TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'completed'
                CHECK (status IN ('completed', 'part_refunded', 'refunded', 'void')),
            void_reason TEXT NOT NULL DEFAULT '',
            void_authoriser TEXT NOT NULL DEFAULT '',
            CHECK (payment_method <> 'comp' OR comp_authoriser <> ''),
            CHECK (status <> 'void' OR void_authoriser <> '')
        );
        CREATE INDEX idx_merch_sales_stall ON merch_sales (stall_id, sold_at);

        CREATE TABLE merch_sale_lines (
            id INTEGER PRIMARY KEY,
            sale_id INTEGER NOT NULL REFERENCES merch_sales (id),
            product_id INTEGER NOT NULL REFERENCES merch_products (id),
            units INTEGER NOT NULL CHECK (units >= 1),
            refunded_units INTEGER NOT NULL DEFAULT 0 CHECK (refunded_units >= 0),
            price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            discount_bp INTEGER NOT NULL DEFAULT 0
                CHECK (discount_bp BETWEEN 0 AND 5000),
            gross_cents INTEGER NOT NULL CHECK (gross_cents >= 0),
            discount_cents INTEGER NOT NULL DEFAULT 0 CHECK (discount_cents >= 0),
            net_cents INTEGER NOT NULL CHECK (net_cents >= 0),
            royalty_bp INTEGER NOT NULL DEFAULT 0 CHECK (royalty_bp >= 0),
            royalty_cents INTEGER NOT NULL DEFAULT 0 CHECK (royalty_cents >= 0),
            tax_bp INTEGER NOT NULL DEFAULT 0 CHECK (tax_bp >= 0),
            tax_cents INTEGER NOT NULL DEFAULT 0 CHECK (tax_cents >= 0),
            CHECK (refunded_units <= units),
            CHECK (gross_cents - discount_cents = net_cents),
            UNIQUE (sale_id, product_id)
        );
        CREATE INDEX idx_merch_sale_lines_product
            ON merch_sale_lines (product_id, sale_id);

        CREATE TABLE merch_refunds (
            id INTEGER PRIMARY KEY,
            sale_id INTEGER NOT NULL REFERENCES merch_sales (id),
            sale_line_id INTEGER NOT NULL REFERENCES merch_sale_lines (id),
            units INTEGER NOT NULL CHECK (units >= 1),
            refund_cents INTEGER NOT NULL CHECK (refund_cents >= 0),
            royalty_reversed_cents INTEGER NOT NULL DEFAULT 0
                CHECK (royalty_reversed_cents >= 0),
            tax_reversed_cents INTEGER NOT NULL DEFAULT 0
                CHECK (tax_reversed_cents >= 0),
            damaged INTEGER NOT NULL DEFAULT 0 CHECK (damaged IN (0, 1)),
            refunded_on TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_merch_refunds_sale ON merch_refunds (sale_id, refunded_on);

        CREATE TABLE merch_movements (
            id INTEGER PRIMARY KEY,
            stall_id INTEGER NOT NULL REFERENCES merch_stalls (id),
            product_id INTEGER NOT NULL REFERENCES merch_products (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('delivery', 'transfer_out', 'transfer_in', 'sale',
                                'refund', 'write_off', 'count_adjustment')),
            units INTEGER NOT NULL,
            moved_on TEXT NOT NULL,
            unit_cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (unit_cost_cents >= 0),
            sale_id INTEGER REFERENCES merch_sales (id),
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_merch_movements_product
            ON merch_movements (product_id, moved_on);

        CREATE TABLE merch_counts (
            id INTEGER PRIMARY KEY,
            stall_id INTEGER NOT NULL REFERENCES merch_stalls (id),
            counted_on TEXT NOT NULL,
            counted_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'posted', 'cancelled')),
            CHECK (status <> 'posted' OR approved_by <> '')
        );
        CREATE UNIQUE INDEX idx_merch_counts_open
            ON merch_counts (stall_id) WHERE status = 'open';

        CREATE TABLE merch_count_lines (
            id INTEGER PRIMARY KEY,
            count_id INTEGER NOT NULL REFERENCES merch_counts (id),
            product_id INTEGER NOT NULL REFERENCES merch_products (id),
            ledger_units INTEGER NOT NULL CHECK (ledger_units >= 0),
            counted_units INTEGER NOT NULL CHECK (counted_units >= 0),
            unit_cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (unit_cost_cents >= 0),
            UNIQUE (count_id, product_id)
        );

        CREATE TABLE merch_royalty_settlements (
            id INTEGER PRIMARY KEY,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 1),
            settled_on TEXT NOT NULL,
            reference TEXT NOT NULL
        );
        CREATE INDEX idx_merch_royalty_production
            ON merch_royalty_settlements (production_id, settled_on);
        """,
    ),
    (
        65,
        """
        CREATE TABLE literary_writers (
            id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL UNIQUE REFERENCES people (id),
            pen_name TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive'))
        );
        CREATE INDEX idx_literary_writers_status
            ON literary_writers (status);

        CREATE TABLE literary_submissions (
            id INTEGER PRIMARY KEY,
            writer_id INTEGER NOT NULL REFERENCES literary_writers (id),
            title TEXT NOT NULL,
            genre TEXT NOT NULL DEFAULT '',
            synopsis TEXT NOT NULL DEFAULT '',
            page_count INTEGER NOT NULL DEFAULT 0
                CHECK (page_count BETWEEN 0 AND 2000),
            cast_size INTEGER NOT NULL DEFAULT 0
                CHECK (cast_size BETWEEN 0 AND 500),
            received_on TEXT NOT NULL,
            turnaround_target_days INTEGER NOT NULL DEFAULT 90
                CHECK (turnaround_target_days BETWEEN 1 AND 730),
            reading_started_on TEXT,
            status TEXT NOT NULL DEFAULT 'received'
                CHECK (status IN ('received', 'in_reading', 'shortlisted',
                                  'rejected', 'optioned', 'withdrawn')),
            decided_on TEXT,
            rejection_category TEXT NOT NULL DEFAULT ''
                CHECK (rejection_category IN
                    ('', 'not_for_us', 'cast_size', 'budget', 'similar_work',
                     'quality', 'rights', 'timing', 'other')),
            rejection_note TEXT NOT NULL DEFAULT '',
            CHECK (reading_started_on IS NULL
                   OR reading_started_on >= received_on),
            CHECK (decided_on IS NULL OR decided_on >= received_on),
            CHECK (status <> 'rejected' OR rejection_category <> ''),
            CHECK (status NOT IN ('shortlisted', 'rejected', 'optioned',
                                  'withdrawn')
                   OR decided_on IS NOT NULL)
        );
        CREATE INDEX idx_literary_submissions_status
            ON literary_submissions (status, received_on);
        CREATE INDEX idx_literary_submissions_writer
            ON literary_submissions (writer_id, status);

        CREATE TABLE literary_reader_reports (
            id INTEGER PRIMARY KEY,
            submission_id INTEGER NOT NULL
                REFERENCES literary_submissions (id),
            reader_name TEXT NOT NULL,
            score INTEGER NOT NULL CHECK (score BETWEEN 1 AND 10),
            recommendation TEXT NOT NULL
                CHECK (recommendation IN ('reject', 'consider', 'shortlist')),
            summary TEXT NOT NULL,
            reported_on TEXT NOT NULL,
            UNIQUE (submission_id, reader_name)
        );
        CREATE INDEX idx_literary_reader_reports_submission
            ON literary_reader_reports (submission_id, reported_on);

        CREATE TABLE literary_commissions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            writer_id INTEGER NOT NULL REFERENCES literary_writers (id),
            submission_id INTEGER REFERENCES literary_submissions (id),
            working_title TEXT NOT NULL,
            editor_name TEXT NOT NULL,
            fee_cents INTEGER NOT NULL CHECK (fee_cents >= 1),
            contract_signed_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'completed', 'cancelled')),
            cancelled_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            kill_fee_bp INTEGER NOT NULL DEFAULT 0
                CHECK (kill_fee_bp BETWEEN 0 AND 10000),
            kill_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (kill_fee_cents >= 0),
            kill_fee_paid_on TEXT,
            kill_fee_reference TEXT NOT NULL DEFAULT '',
            CHECK (cancelled_on IS NULL
                   OR cancelled_on >= contract_signed_on),
            CHECK (status <> 'cancelled'
                   OR (cancelled_on IS NOT NULL AND cancel_reason <> '')),
            CHECK (kill_fee_paid_on IS NULL OR kill_fee_reference <> '')
        );
        CREATE INDEX idx_literary_commissions_writer
            ON literary_commissions (writer_id, status);
        CREATE INDEX idx_literary_commissions_status
            ON literary_commissions (status, contract_signed_on);

        CREATE TABLE literary_milestones (
            id INTEGER PRIMARY KEY,
            commission_id INTEGER NOT NULL
                REFERENCES literary_commissions (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('signing', 'first_draft', 'second_draft',
                                'final')),
            percent_bp INTEGER NOT NULL
                CHECK (percent_bp BETWEEN 1 AND 10000),
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'delivered', 'accepted',
                                  'paid', 'waived')),
            accepted_by TEXT NOT NULL DEFAULT '',
            accepted_on TEXT,
            paid_on TEXT,
            payment_reference TEXT NOT NULL DEFAULT '',
            UNIQUE (commission_id, kind),
            CHECK (status NOT IN ('accepted', 'paid')
                   OR (accepted_by <> '' AND accepted_on IS NOT NULL)),
            CHECK (status <> 'paid'
                   OR (paid_on IS NOT NULL AND payment_reference <> ''))
        );
        CREATE INDEX idx_literary_milestones_due
            ON literary_milestones (status, due_on);

        CREATE TABLE literary_drafts (
            id INTEGER PRIMARY KEY,
            commission_id INTEGER NOT NULL
                REFERENCES literary_commissions (id),
            draft_number INTEGER NOT NULL CHECK (draft_number >= 1),
            milestone_kind TEXT NOT NULL DEFAULT ''
                CHECK (milestone_kind IN
                    ('', 'first_draft', 'second_draft', 'final')),
            submitted_on TEXT NOT NULL,
            deadline_on TEXT,
            page_count INTEGER NOT NULL
                CHECK (page_count BETWEEN 1 AND 2000),
            word_count INTEGER NOT NULL
                CHECK (word_count BETWEEN 1 AND 2000000),
            UNIQUE (commission_id, draft_number)
        );
        CREATE UNIQUE INDEX idx_literary_drafts_milestone
            ON literary_drafts (commission_id, milestone_kind)
            WHERE milestone_kind <> '';
        CREATE INDEX idx_literary_drafts_commission
            ON literary_drafts (commission_id, draft_number);

        CREATE TABLE literary_draft_notes (
            id INTEGER PRIMARY KEY,
            draft_id INTEGER NOT NULL REFERENCES literary_drafts (id),
            author_name TEXT NOT NULL,
            verdict TEXT NOT NULL
                CHECK (verdict IN ('accept', 'revise', 'reject')),
            note TEXT NOT NULL,
            noted_on TEXT NOT NULL
        );
        CREATE INDEX idx_literary_draft_notes_draft
            ON literary_draft_notes (draft_id, noted_on);

        CREATE TABLE literary_readings (
            id INTEGER PRIMARY KEY,
            draft_id INTEGER NOT NULL REFERENCES literary_drafts (id),
            kind TEXT NOT NULL CHECK (kind IN ('workshop', 'reading')),
            scheduled_on TEXT NOT NULL,
            room TEXT NOT NULL,
            cast_size INTEGER NOT NULL CHECK (cast_size BETWEEN 1 AND 500),
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'cancelled')),
            outcome TEXT NOT NULL DEFAULT ''
                CHECK (outcome IN ('', 'proceed', 'revise', 'abandon')),
            completed_on TEXT,
            audience_size INTEGER NOT NULL DEFAULT 0
                CHECK (audience_size BETWEEN 0 AND 100000),
            notes TEXT NOT NULL DEFAULT '',
            cancel_reason TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'completed'
                   OR (outcome <> '' AND completed_on IS NOT NULL)),
            CHECK (status <> 'cancelled' OR cancel_reason <> '')
        );
        CREATE INDEX idx_literary_readings_draft
            ON literary_readings (draft_id, scheduled_on);
        CREATE INDEX idx_literary_readings_status
            ON literary_readings (status, scheduled_on);

        CREATE TABLE literary_options (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            writer_id INTEGER NOT NULL REFERENCES literary_writers (id),
            submission_id INTEGER REFERENCES literary_submissions (id),
            commission_id INTEGER REFERENCES literary_commissions (id),
            title TEXT NOT NULL,
            fee_cents INTEGER NOT NULL CHECK (fee_cents >= 0),
            starts_on TEXT NOT NULL,
            period_months INTEGER NOT NULL
                CHECK (period_months BETWEEN 1 AND 120),
            expires_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'exercised', 'lapsed')),
            production_id INTEGER REFERENCES productions (id),
            exercised_on TEXT,
            lapsed_on TEXT,
            CHECK ((submission_id IS NULL) <> (commission_id IS NULL)),
            CHECK (expires_on > starts_on),
            CHECK (status <> 'exercised'
                   OR (production_id IS NOT NULL
                       AND exercised_on IS NOT NULL)),
            CHECK (status <> 'lapsed' OR lapsed_on IS NOT NULL)
        );
        CREATE INDEX idx_literary_options_status
            ON literary_options (status, expires_on);
        CREATE INDEX idx_literary_options_writer
            ON literary_options (writer_id, status);
        CREATE UNIQUE INDEX idx_literary_options_live_submission
            ON literary_options (submission_id)
            WHERE status = 'active' AND submission_id IS NOT NULL;
        CREATE UNIQUE INDEX idx_literary_options_live_commission
            ON literary_options (commission_id)
            WHERE status = 'active' AND commission_id IS NOT NULL;

        CREATE TABLE literary_option_renewals (
            id INTEGER PRIMARY KEY,
            option_id INTEGER NOT NULL REFERENCES literary_options (id),
            renewed_on TEXT NOT NULL,
            extra_months INTEGER NOT NULL
                CHECK (extra_months BETWEEN 1 AND 120),
            fee_cents INTEGER NOT NULL CHECK (fee_cents >= 0),
            new_expires_on TEXT NOT NULL
        );
        CREATE INDEX idx_literary_option_renewals_option
            ON literary_option_renewals (option_id, renewed_on);
        """,
    ),
    (
        66,
        """
        CREATE TABLE hospitality_spaces (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'suite'
                CHECK (kind IN ('suite', 'lounge', 'private_bar', 'other')),
            capacity INTEGER NOT NULL CHECK (capacity BETWEEN 1 AND 10000),
            hire_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (hire_fee_cents >= 0),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'maintenance', 'closed')),
            UNIQUE (venue_id, code)
        );
        CREATE INDEX idx_hospitality_spaces_venue
            ON hospitality_spaces (venue_id, status);

        CREATE TABLE hospitality_packages (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            tier TEXT NOT NULL DEFAULT 'standard'
                CHECK (tier IN ('standard', 'premium', 'vip')),
            price_per_person_cents INTEGER NOT NULL
                CHECK (price_per_person_cents >= 0),
            includes TEXT NOT NULL DEFAULT '',
            min_guests INTEGER NOT NULL DEFAULT 1
                CHECK (min_guests BETWEEN 1 AND 10000),
            max_guests INTEGER NOT NULL
                CHECK (max_guests BETWEEN 1 AND 10000),
            production_id INTEGER REFERENCES productions (id),
            valid_from TEXT NOT NULL,
            valid_to TEXT,
            tax_bp INTEGER NOT NULL DEFAULT 0
                CHECK (tax_bp BETWEEN 0 AND 10000),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'on_sale', 'withdrawn')),
            CHECK (max_guests >= min_guests),
            CHECK (valid_to IS NULL OR valid_to >= valid_from)
        );
        CREATE INDEX idx_hospitality_packages_status
            ON hospitality_packages (status, tier);
        CREATE INDEX idx_hospitality_packages_production
            ON hospitality_packages (production_id, status);

        CREATE TABLE hospitality_bookings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            space_id INTEGER NOT NULL REFERENCES hospitality_spaces (id),
            package_id INTEGER NOT NULL REFERENCES hospitality_packages (id),
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            organisation TEXT NOT NULL,
            contact_name TEXT NOT NULL,
            contact_email TEXT NOT NULL DEFAULT '',
            guests INTEGER NOT NULL CHECK (guests BETWEEN 1 AND 10000),
            status TEXT NOT NULL DEFAULT 'enquiry'
                CHECK (status IN ('enquiry', 'provisional', 'confirmed',
                                  'fulfilled', 'cancelled', 'no_show')),
            booked_by TEXT NOT NULL,
            enquiry_on TEXT NOT NULL,
            hold_expires_on TEXT,
            deposit_bp INTEGER NOT NULL DEFAULT 2500
                CHECK (deposit_bp BETWEEN 0 AND 10000),
            deposit_due_on TEXT NOT NULL,
            balance_due_on TEXT NOT NULL,
            price_per_person_cents INTEGER NOT NULL
                CHECK (price_per_person_cents >= 0),
            hire_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (hire_fee_cents >= 0),
            tax_bp INTEGER NOT NULL DEFAULT 0
                CHECK (tax_bp BETWEEN 0 AND 10000),
            subtotal_cents INTEGER NOT NULL CHECK (subtotal_cents >= 0),
            tax_cents INTEGER NOT NULL DEFAULT 0 CHECK (tax_cents >= 0),
            total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
            final_numbers_days INTEGER NOT NULL DEFAULT 7
                CHECK (final_numbers_days BETWEEN 0 AND 90),
            actual_guests INTEGER
                CHECK (actual_guests IS NULL
                       OR actual_guests BETWEEN 0 AND 10000),
            fulfilled_on TEXT,
            cancelled_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            refund_bp INTEGER NOT NULL DEFAULT 0
                CHECK (refund_bp BETWEEN 0 AND 10000),
            refund_due_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_due_cents >= 0),
            refund_approved_by TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (total_cents = subtotal_cents + tax_cents),
            CHECK (deposit_due_on <= balance_due_on),
            CHECK (status <> 'provisional' OR hold_expires_on IS NOT NULL),
            CHECK (status <> 'fulfilled'
                   OR (fulfilled_on IS NOT NULL
                       AND actual_guests IS NOT NULL)),
            CHECK (status <> 'cancelled'
                   OR (cancelled_on IS NOT NULL AND cancel_reason <> '')),
            CHECK (refund_due_cents = 0 OR refund_approved_by <> '')
        );
        CREATE INDEX idx_hospitality_bookings_space_performance
            ON hospitality_bookings (space_id, performance_id, status);
        CREATE INDEX idx_hospitality_bookings_status_balance
            ON hospitality_bookings (status, balance_due_on);
        CREATE INDEX idx_hospitality_bookings_package
            ON hospitality_bookings (package_id, status);
        CREATE INDEX idx_hospitality_bookings_performance
            ON hospitality_bookings (performance_id, status);
        CREATE INDEX idx_hospitality_bookings_hold
            ON hospitality_bookings (status, hold_expires_on);

        CREATE TABLE hospitality_payments (
            id INTEGER PRIMARY KEY,
            booking_id INTEGER NOT NULL
                REFERENCES hospitality_bookings (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('deposit', 'balance', 'refund')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 1),
            method TEXT NOT NULL DEFAULT 'bank_transfer'
                CHECK (method IN ('bank_transfer', 'card', 'cash',
                                  'cheque', 'other')),
            reference TEXT NOT NULL,
            paid_on TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            CHECK (kind <> 'refund'
                   OR (approved_by <> '' AND reason <> ''))
        );
        CREATE INDEX idx_hospitality_payments_booking
            ON hospitality_payments (booking_id, kind, paid_on);

        CREATE TABLE hospitality_addons (
            id INTEGER PRIMARY KEY,
            booking_id INTEGER NOT NULL
                REFERENCES hospitality_bookings (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('champagne', 'programmes',
                                'parking_passes', 'host', 'other')),
            description TEXT NOT NULL DEFAULT '',
            quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 10000),
            unit_price_cents INTEGER NOT NULL
                CHECK (unit_price_cents >= 0),
            total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
            added_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'removed')),
            removed_on TEXT,
            remove_reason TEXT NOT NULL DEFAULT '',
            CHECK (total_cents = quantity * unit_price_cents),
            CHECK (status <> 'removed'
                   OR (removed_on IS NOT NULL AND remove_reason <> ''))
        );
        CREATE INDEX idx_hospitality_addons_booking
            ON hospitality_addons (booking_id, status);

        CREATE TABLE hospitality_requirements (
            id INTEGER PRIMARY KEY,
            booking_id INTEGER NOT NULL
                REFERENCES hospitality_bookings (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('dietary', 'access', 'other')),
            label TEXT NOT NULL,
            guest_count INTEGER NOT NULL
                CHECK (guest_count BETWEEN 1 AND 10000),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (booking_id, kind, label)
        );
        CREATE INDEX idx_hospitality_requirements_booking
            ON hospitality_requirements (booking_id, kind);

        CREATE TABLE hospitality_invoices (
            id INTEGER PRIMARY KEY,
            booking_id INTEGER NOT NULL
                REFERENCES hospitality_bookings (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('invoice', 'credit_note')),
            number TEXT NOT NULL UNIQUE,
            year INTEGER NOT NULL CHECK (year BETWEEN 2000 AND 2100),
            sequence INTEGER NOT NULL CHECK (sequence >= 1),
            subtotal_cents INTEGER NOT NULL CHECK (subtotal_cents >= 0),
            tax_bp INTEGER NOT NULL DEFAULT 0
                CHECK (tax_bp BETWEEN 0 AND 10000),
            tax_cents INTEGER NOT NULL DEFAULT 0 CHECK (tax_cents >= 0),
            total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
            issued_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            issued_by TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'issued'
                CHECK (status IN ('issued', 'paid', 'credited', 'void')),
            paid_on TEXT,
            void_reason TEXT NOT NULL DEFAULT '',
            CHECK (total_cents = subtotal_cents + tax_cents),
            CHECK (due_on >= issued_on),
            CHECK (status <> 'paid' OR paid_on IS NOT NULL),
            CHECK (status <> 'void' OR void_reason <> ''),
            UNIQUE (kind, year, sequence)
        );
        CREATE INDEX idx_hospitality_invoices_booking
            ON hospitality_invoices (booking_id, kind, status);
        CREATE INDEX idx_hospitality_invoices_status_due
            ON hospitality_invoices (status, due_on);
        CREATE UNIQUE INDEX idx_hospitality_invoices_live
            ON hospitality_invoices (booking_id)
            WHERE kind = 'invoice' AND status IN ('issued', 'paid');
        CREATE UNIQUE INDEX idx_hospitality_credit_notes_live
            ON hospitality_invoices (booking_id)
            WHERE kind = 'credit_note' AND status = 'issued';
        """,
    ),
    (
        67,
        """
        CREATE TABLE sponsors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            sector TEXT NOT NULL DEFAULT '',
            contact_name TEXT NOT NULL DEFAULT '',
            contact_email TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'prospect'
                CHECK (status IN ('prospect', 'active', 'lapsed',
                                  'blocked')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_sponsors_status ON sponsors (status, sector);

        CREATE TABLE sponsorship_packages (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            tier TEXT NOT NULL DEFAULT 'partner'
                CHECK (tier IN ('title', 'presenting', 'principal',
                                'partner', 'supporter')),
            headline_value_cents INTEGER NOT NULL
                CHECK (headline_value_cents >= 1),
            max_available INTEGER NOT NULL DEFAULT 1
                CHECK (max_available BETWEEN 1 AND 1000),
            production_id INTEGER REFERENCES productions (id),
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'on_sale', 'withdrawn'))
        );
        CREATE INDEX idx_sponsorship_packages_status
            ON sponsorship_packages (status, tier);
        CREATE INDEX idx_sponsorship_packages_production
            ON sponsorship_packages (production_id, status);

        CREATE TABLE sponsorship_package_benefits (
            id INTEGER PRIMARY KEY,
            package_id INTEGER NOT NULL
                REFERENCES sponsorship_packages (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('naming_rights', 'logo_placement',
                                'tickets', 'hospitality', 'advertising',
                                'activation', 'other')),
            description TEXT NOT NULL,
            quantity INTEGER NOT NULL
                CHECK (quantity BETWEEN 1 AND 100000),
            unit_value_cents INTEGER NOT NULL DEFAULT 0
                CHECK (unit_value_cents >= 0),
            total_value_cents INTEGER NOT NULL DEFAULT 0
                CHECK (total_value_cents >= 0),
            CHECK (total_value_cents = quantity * unit_value_cents),
            UNIQUE (package_id, kind, description)
        );
        CREATE INDEX idx_sponsorship_package_benefits_package
            ON sponsorship_package_benefits (package_id, kind);

        CREATE TABLE sponsorship_agreements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            sponsor_id INTEGER NOT NULL REFERENCES sponsors (id),
            package_id INTEGER NOT NULL
                REFERENCES sponsorship_packages (id),
            term_start TEXT NOT NULL,
            term_end TEXT NOT NULL,
            cash_cents INTEGER NOT NULL CHECK (cash_cents >= 0),
            in_kind_cents INTEGER NOT NULL DEFAULT 0
                CHECK (in_kind_cents >= 0),
            total_cents INTEGER NOT NULL CHECK (total_cents >= 1),
            headline_snapshot_cents INTEGER NOT NULL
                CHECK (headline_snapshot_cents >= 1),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'proposed', 'signed',
                                  'active', 'completed', 'declined',
                                  'terminated')),
            renewal_status TEXT NOT NULL DEFAULT 'none'
                CHECK (renewal_status IN ('none', 'in_discussion',
                                          'offered', 'renewed',
                                          'lapsed')),
            renewed_from_id INTEGER
                REFERENCES sponsorship_agreements (id),
            created_by TEXT NOT NULL,
            proposed_on TEXT,
            signed_on TEXT,
            activated_on TEXT,
            completed_on TEXT,
            declined_on TEXT,
            decline_reason TEXT NOT NULL DEFAULT '',
            terminated_on TEXT,
            termination_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (total_cents = cash_cents + in_kind_cents),
            CHECK (term_end >= term_start),
            CHECK (status NOT IN ('signed', 'active', 'completed',
                                  'terminated')
                   OR signed_on IS NOT NULL),
            CHECK (signed_on IS NULL OR signed_on <= term_end),
            CHECK (status <> 'active' OR activated_on IS NOT NULL),
            CHECK (status <> 'completed'
                   OR (completed_on IS NOT NULL
                       AND completed_on > term_end)),
            CHECK (status <> 'declined'
                   OR (declined_on IS NOT NULL
                       AND decline_reason <> '')),
            CHECK (status <> 'terminated'
                   OR (terminated_on IS NOT NULL
                       AND termination_reason <> ''
                       AND terminated_on BETWEEN term_start AND term_end)),
            CHECK (renewed_from_id IS NULL OR renewed_from_id <> id)
        );
        CREATE INDEX idx_sponsorship_agreements_sponsor
            ON sponsorship_agreements (sponsor_id, status);
        CREATE INDEX idx_sponsorship_agreements_package
            ON sponsorship_agreements (package_id, status, term_start,
                                       term_end);
        CREATE INDEX idx_sponsorship_agreements_status_end
            ON sponsorship_agreements (status, term_end);
        CREATE INDEX idx_sponsorship_agreements_renewal
            ON sponsorship_agreements (renewal_status, term_end);

        CREATE TABLE sponsorship_benefits (
            id INTEGER PRIMARY KEY,
            agreement_id INTEGER NOT NULL
                REFERENCES sponsorship_agreements (id),
            package_benefit_id INTEGER
                REFERENCES sponsorship_package_benefits (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('naming_rights', 'logo_placement',
                                'tickets', 'hospitality', 'advertising',
                                'activation', 'other')),
            description TEXT NOT NULL,
            quantity INTEGER NOT NULL
                CHECK (quantity BETWEEN 1 AND 100000),
            delivered_quantity INTEGER NOT NULL DEFAULT 0
                CHECK (delivered_quantity BETWEEN 0 AND quantity),
            unit_value_cents INTEGER NOT NULL DEFAULT 0
                CHECK (unit_value_cents >= 0),
            total_value_cents INTEGER NOT NULL DEFAULT 0
                CHECK (total_value_cents >= 0),
            due_on TEXT NOT NULL,
            scheduled_on TEXT,
            delivered_on TEXT,
            last_delivered_on TEXT,
            waived_on TEXT,
            waive_reason TEXT NOT NULL DEFAULT '',
            missed_on TEXT,
            source TEXT NOT NULL DEFAULT 'adhoc'
                CHECK (source IN ('package', 'adhoc')),
            status TEXT NOT NULL DEFAULT 'promised'
                CHECK (status IN ('promised', 'scheduled', 'delivered',
                                  'waived', 'missed')),
            CHECK (total_value_cents = quantity * unit_value_cents),
            CHECK (status <> 'scheduled' OR scheduled_on IS NOT NULL),
            CHECK (status <> 'delivered'
                   OR (delivered_on IS NOT NULL
                       AND delivered_quantity = quantity)),
            CHECK (status <> 'waived'
                   OR (waived_on IS NOT NULL AND waive_reason <> '')),
            CHECK (status <> 'missed' OR missed_on IS NOT NULL),
            CHECK (scheduled_on IS NULL OR scheduled_on <= due_on)
        );
        CREATE INDEX idx_sponsorship_benefits_agreement
            ON sponsorship_benefits (agreement_id, status, due_on);
        CREATE INDEX idx_sponsorship_benefits_due
            ON sponsorship_benefits (status, due_on);

        CREATE TABLE sponsorship_instalments (
            id INTEGER PRIMARY KEY,
            agreement_id INTEGER NOT NULL
                REFERENCES sponsorship_agreements (id),
            seq INTEGER NOT NULL CHECK (seq BETWEEN 1 AND 1000),
            due_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 1),
            UNIQUE (agreement_id, seq)
        );
        CREATE INDEX idx_sponsorship_instalments_agreement
            ON sponsorship_instalments (agreement_id, seq);
        CREATE INDEX idx_sponsorship_instalments_due
            ON sponsorship_instalments (due_on);

        CREATE TABLE sponsorship_agreement_payments (
            id INTEGER PRIMARY KEY,
            agreement_id INTEGER NOT NULL
                REFERENCES sponsorship_agreements (id),
            kind TEXT NOT NULL CHECK (kind IN ('payment', 'refund')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 1),
            method TEXT NOT NULL DEFAULT 'bank_transfer'
                CHECK (method IN ('bank_transfer', 'card', 'cash',
                                  'cheque', 'other')),
            reference TEXT NOT NULL,
            paid_on TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            CHECK (kind <> 'refund'
                   OR (approved_by <> '' AND reason <> '')),
            UNIQUE (agreement_id, reference)
        );
        CREATE INDEX idx_sponsorship_agreement_payments
            ON sponsorship_agreement_payments (agreement_id, kind, paid_on);
        """,
    ),
    (
        68,
        """
        CREATE TABLE festivals (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            edition_year INTEGER NOT NULL
                CHECK (edition_year BETWEEN 2000 AND 2100),
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            submission_deadline_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'open_for_submissions',
                                  'programming', 'on_sale', 'live',
                                  'completed', 'cancelled')),
            default_turnaround_minutes INTEGER NOT NULL DEFAULT 30
                CHECK (default_turnaround_minutes BETWEEN 0 AND 480),
            default_split_bp INTEGER NOT NULL DEFAULT 7000
                CHECK (default_split_bp BETWEEN 0 AND 10000),
            default_slot_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (default_slot_fee_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on),
            CHECK (submission_deadline_on <= starts_on)
        );
        CREATE INDEX idx_festivals_venue_status
            ON festivals (venue_id, status);
        CREATE INDEX idx_festivals_dates
            ON festivals (starts_on, ends_on, status);

        CREATE TABLE festival_companies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            contact_name TEXT NOT NULL DEFAULT '',
            contact_email TEXT NOT NULL,
            home_city TEXT NOT NULL DEFAULT '',
            home_country TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'invited'
                CHECK (status IN ('invited', 'applied', 'confirmed',
                                  'withdrawn', 'blacklisted')),
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'blacklisted' OR status_reason <> '')
        );
        CREATE INDEX idx_festival_companies_status
            ON festival_companies (status, home_country);

        CREATE TABLE festival_submissions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            festival_id INTEGER NOT NULL REFERENCES festivals (id),
            company_id INTEGER NOT NULL
                REFERENCES festival_companies (id),
            title TEXT NOT NULL,
            genre TEXT NOT NULL DEFAULT 'theatre'
                CHECK (genre IN ('theatre', 'dance', 'music', 'comedy',
                                 'circus', 'spoken_word', 'family',
                                 'immersive', 'other')),
            runtime_minutes INTEGER NOT NULL
                CHECK (runtime_minutes BETWEEN 1 AND 720),
            company_size INTEGER NOT NULL
                CHECK (company_size BETWEEN 1 AND 500),
            asking_guarantee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (asking_guarantee_cents >= 0),
            agreed_guarantee_cents INTEGER
                CHECK (agreed_guarantee_cents IS NULL
                       OR agreed_guarantee_cents >= 0),
            synopsis TEXT NOT NULL DEFAULT '',
            submitted_on TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'submitted'
                CHECK (state IN ('submitted', 'under_review',
                                 'shortlisted', 'accepted', 'rejected',
                                 'waitlisted', 'withdrawn')),
            decided_on TEXT,
            decision_reason TEXT NOT NULL DEFAULT '',
            CHECK (state <> 'accepted'
                   OR agreed_guarantee_cents IS NOT NULL),
            CHECK (state <> 'rejected' OR decision_reason <> '')
        );
        CREATE INDEX idx_festival_submissions_festival_state
            ON festival_submissions (festival_id, state, submitted_on);
        CREATE INDEX idx_festival_submissions_company
            ON festival_submissions (company_id, state);
        CREATE UNIQUE INDEX idx_festival_submissions_live_title
            ON festival_submissions (festival_id, company_id, lower(title))
            WHERE state NOT IN ('rejected', 'withdrawn');

        CREATE TABLE festival_slots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            festival_id INTEGER NOT NULL REFERENCES festivals (id),
            submission_id INTEGER NOT NULL
                REFERENCES festival_submissions (id),
            company_id INTEGER NOT NULL
                REFERENCES festival_companies (id),
            stage_id INTEGER NOT NULL REFERENCES stages (id),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            turnaround_minutes INTEGER NOT NULL DEFAULT 30
                CHECK (turnaround_minutes BETWEEN 0 AND 480),
            capacity INTEGER NOT NULL
                CHECK (capacity BETWEEN 1 AND 100000),
            ticket_price_cents INTEGER NOT NULL DEFAULT 0
                CHECK (ticket_price_cents >= 0),
            slot_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (slot_fee_cents >= 0),
            split_bp INTEGER NOT NULL DEFAULT 7000
                CHECK (split_bp BETWEEN 0 AND 10000),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'confirmed',
                                  'performed', 'cancelled')),
            tickets_sold INTEGER NOT NULL DEFAULT 0
                CHECK (tickets_sold >= 0),
            gross_cents INTEGER NOT NULL DEFAULT 0
                CHECK (gross_cents >= 0),
            refunds_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refunds_cents >= 0),
            boxoffice_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            CHECK (ends_at > starts_at),
            CHECK (tickets_sold <= capacity),
            CHECK (refunds_cents <= gross_cents),
            CHECK (status <> 'cancelled' OR cancel_reason <> ''),
            CHECK (boxoffice_on IS NULL OR status = 'performed')
        );
        CREATE INDEX idx_festival_slots_festival_start
            ON festival_slots (festival_id, starts_at, status);
        CREATE INDEX idx_festival_slots_stage_start
            ON festival_slots (stage_id, starts_at, status);
        CREATE INDEX idx_festival_slots_company_start
            ON festival_slots (company_id, starts_at, status);
        CREATE INDEX idx_festival_slots_submission
            ON festival_slots (submission_id, status);

        CREATE TABLE festival_settlements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            festival_id INTEGER NOT NULL REFERENCES festivals (id),
            company_id INTEGER NOT NULL
                REFERENCES festival_companies (id),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'issued', 'part_paid',
                                  'paid', 'void')),
            as_of TEXT NOT NULL,
            guarantee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (guarantee_cents >= 0),
            gross_cents INTEGER NOT NULL DEFAULT 0
                CHECK (gross_cents >= 0),
            refunds_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refunds_cents >= 0),
            net_cents INTEGER NOT NULL DEFAULT 0
                CHECK (net_cents >= 0),
            share_cents INTEGER NOT NULL DEFAULT 0
                CHECK (share_cents >= 0),
            guarantee_topup_cents INTEGER NOT NULL DEFAULT 0
                CHECK (guarantee_topup_cents >= 0),
            fees_cents INTEGER NOT NULL DEFAULT 0
                CHECK (fees_cents >= 0),
            amount_due_cents INTEGER NOT NULL DEFAULT 0,
            paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (paid_cents >= 0),
            created_by TEXT NOT NULL,
            issued_on TEXT,
            due_on TEXT,
            issued_by TEXT NOT NULL DEFAULT '',
            paid_on TEXT,
            void_reason TEXT NOT NULL DEFAULT '',
            void_approved_by TEXT NOT NULL DEFAULT '',
            CHECK (net_cents = gross_cents - refunds_cents),
            CHECK (amount_due_cents
                   = share_cents + guarantee_topup_cents - fees_cents),
            CHECK (paid_cents <= abs(amount_due_cents)),
            CHECK (due_on IS NULL OR issued_on IS NULL
                   OR due_on >= issued_on),
            CHECK (status NOT IN ('issued', 'part_paid', 'paid')
                   OR (issued_on IS NOT NULL AND due_on IS NOT NULL)),
            CHECK (status <> 'paid' OR paid_on IS NOT NULL),
            CHECK (status <> 'void'
                   OR (void_reason <> '' AND void_approved_by <> ''))
        );
        CREATE INDEX idx_festival_settlements_festival_status
            ON festival_settlements (festival_id, status, due_on);
        CREATE INDEX idx_festival_settlements_company
            ON festival_settlements (company_id, status);
        CREATE UNIQUE INDEX idx_festival_settlements_live
            ON festival_settlements (festival_id, company_id)
            WHERE status IN ('draft', 'issued', 'part_paid', 'paid');

        CREATE TABLE festival_settlement_lines (
            id INTEGER PRIMARY KEY,
            settlement_id INTEGER NOT NULL
                REFERENCES festival_settlements (id),
            slot_id INTEGER NOT NULL REFERENCES festival_slots (id),
            tickets_sold INTEGER NOT NULL DEFAULT 0
                CHECK (tickets_sold >= 0),
            gross_cents INTEGER NOT NULL CHECK (gross_cents >= 0),
            refunds_cents INTEGER NOT NULL CHECK (refunds_cents >= 0),
            net_cents INTEGER NOT NULL CHECK (net_cents >= 0),
            split_bp INTEGER NOT NULL
                CHECK (split_bp BETWEEN 0 AND 10000),
            share_cents INTEGER NOT NULL CHECK (share_cents >= 0),
            slot_fee_cents INTEGER NOT NULL CHECK (slot_fee_cents >= 0),
            line_due_cents INTEGER NOT NULL,
            CHECK (net_cents = gross_cents - refunds_cents),
            CHECK (line_due_cents = share_cents - slot_fee_cents),
            UNIQUE (settlement_id, slot_id)
        );
        CREATE INDEX idx_festival_settlement_lines_settlement
            ON festival_settlement_lines (settlement_id);
        CREATE INDEX idx_festival_settlement_lines_slot
            ON festival_settlement_lines (slot_id);

        CREATE TABLE festival_payments (
            id INTEGER PRIMARY KEY,
            settlement_id INTEGER NOT NULL
                REFERENCES festival_settlements (id),
            direction TEXT NOT NULL
                CHECK (direction IN ('to_company', 'from_company')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 1),
            method TEXT NOT NULL DEFAULT 'bank_transfer'
                CHECK (method IN ('bank_transfer', 'card', 'cash',
                                  'cheque', 'other')),
            reference TEXT NOT NULL,
            paid_on TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            CHECK (reference <> '')
        );
        CREATE INDEX idx_festival_payments_settlement
            ON festival_payments (settlement_id, paid_on);
        """,
    ),
    (
        69,
        """
        CREATE TABLE commissioners (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'venue'
                CHECK (kind IN ('venue', 'company', 'funder',
                                'festival', 'individual')),
            contact_email TEXT NOT NULL,
            contact_name TEXT NOT NULL DEFAULT '',
            home_city TEXT NOT NULL DEFAULT '',
            home_country TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive', 'blocked')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_commissioners_status
            ON commissioners (status, kind);

        CREATE TABLE commissioning_artists (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'individual'
                CHECK (kind IN ('individual', 'company', 'collective')),
            contact_email TEXT NOT NULL,
            person_id INTEGER REFERENCES people (id),
            home_city TEXT NOT NULL DEFAULT '',
            home_country TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive', 'blocked')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_commissioning_artists_status
            ON commissioning_artists (status, kind);
        CREATE INDEX idx_commissioning_artists_person
            ON commissioning_artists (person_id);

        CREATE TABLE commissions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            commissioner_id INTEGER NOT NULL
                REFERENCES commissioners (id),
            artist_id INTEGER NOT NULL
                REFERENCES commissioning_artists (id),
            brief TEXT NOT NULL,
            form TEXT NOT NULL DEFAULT 'play'
                CHECK (form IN ('play', 'musical', 'dance', 'opera',
                                'circus', 'spoken_word', 'immersive',
                                'other')),
            fee_cents INTEGER NOT NULL
                CHECK (fee_cents BETWEEN 1 AND 100000000),
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'contracted',
                                  'in_development', 'delivered',
                                  'premiered', 'cancelled')),
            proposed_on TEXT NOT NULL,
            contracted_on TEXT,
            development_started_on TEXT,
            delivered_on TEXT,
            premiered_on TEXT,
            cancelled_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            cancel_approved_by TEXT NOT NULL DEFAULT '',
            premiere_venue_id INTEGER REFERENCES venues (id),
            exclusivity_starts_on TEXT,
            exclusivity_ends_on TEXT,
            created_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (brief <> ''),
            CHECK ((exclusivity_starts_on IS NULL)
                   = (exclusivity_ends_on IS NULL)),
            CHECK (exclusivity_starts_on IS NULL
                   OR exclusivity_ends_on >= exclusivity_starts_on),
            CHECK (exclusivity_starts_on IS NULL
                   OR premiere_venue_id IS NOT NULL),
            CHECK (status NOT IN ('contracted', 'in_development',
                                  'delivered', 'premiered')
                   OR contracted_on IS NOT NULL),
            CHECK (status NOT IN ('in_development', 'delivered',
                                  'premiered')
                   OR development_started_on IS NOT NULL),
            CHECK (status NOT IN ('delivered', 'premiered')
                   OR delivered_on IS NOT NULL),
            CHECK (status <> 'premiered'
                   OR (premiered_on IS NOT NULL
                       AND premiere_venue_id IS NOT NULL)),
            CHECK (status <> 'cancelled'
                   OR (cancelled_on IS NOT NULL
                       AND cancel_reason <> ''))
        );
        CREATE INDEX idx_commissions_status
            ON commissions (status, proposed_on);
        CREATE INDEX idx_commissions_commissioner
            ON commissions (commissioner_id, status);
        CREATE INDEX idx_commissions_artist
            ON commissions (artist_id, status);
        CREATE INDEX idx_commissions_premiere
            ON commissions (premiere_venue_id,
                            exclusivity_starts_on,
                            exclusivity_ends_on);
        CREATE UNIQUE INDEX idx_commissions_live_work
            ON commissions (artist_id, commissioner_id, lower(title))
            WHERE status <> 'cancelled';

        CREATE TABLE commission_milestones (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            commission_id INTEGER NOT NULL
                REFERENCES commissions (id),
            seq INTEGER NOT NULL CHECK (seq BETWEEN 1 AND 100),
            title TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'draft'
                CHECK (kind IN ('outline', 'draft', 'workshop',
                                'rehearsal_draft', 'final', 'other')),
            due_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 100000000),
            state TEXT NOT NULL DEFAULT 'pending'
                CHECK (state IN ('pending', 'submitted', 'approved',
                                 'rejected', 'waived')),
            submitted_on TEXT,
            submitted_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decision_reason TEXT NOT NULL DEFAULT '',
            UNIQUE (commission_id, seq),
            CHECK (state NOT IN ('submitted', 'approved', 'rejected')
                   OR submitted_on IS NOT NULL),
            CHECK (state NOT IN ('approved', 'rejected', 'waived')
                   OR decided_on IS NOT NULL),
            CHECK (state NOT IN ('rejected', 'waived')
                   OR decision_reason <> '')
        );
        CREATE INDEX idx_commission_milestones_commission
            ON commission_milestones (commission_id, seq);
        CREATE INDEX idx_commission_milestones_due
            ON commission_milestones (state, due_on);

        CREATE TABLE commission_payments (
            id INTEGER PRIMARY KEY,
            commission_id INTEGER NOT NULL
                REFERENCES commissions (id),
            milestone_id INTEGER NOT NULL
                REFERENCES commission_milestones (id),
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 100000000),
            method TEXT NOT NULL DEFAULT 'bank_transfer'
                CHECK (method IN ('bank_transfer', 'card', 'cash',
                                  'cheque', 'other')),
            reference TEXT NOT NULL,
            paid_on TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            UNIQUE (commission_id, reference),
            CHECK (reference <> '')
        );
        CREATE INDEX idx_commission_payments_commission
            ON commission_payments (commission_id, paid_on);
        CREATE INDEX idx_commission_payments_milestone
            ON commission_payments (milestone_id);

        CREATE TABLE commission_readings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            commission_id INTEGER NOT NULL
                REFERENCES commissions (id),
            venue_id INTEGER REFERENCES venues (id),
            scheduled_at TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 120
                CHECK (duration_minutes BETWEEN 15 AND 720),
            kind TEXT NOT NULL DEFAULT 'workshop'
                CHECK (kind IN ('workshop', 'reading', 'showing',
                                'table_read')),
            facilitator TEXT NOT NULL DEFAULT '',
            audience_capacity INTEGER NOT NULL DEFAULT 0
                CHECK (audience_capacity BETWEEN 0 AND 100000),
            audience_count INTEGER
                CHECK (audience_count IS NULL
                       OR audience_count BETWEEN 0 AND 100000),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed',
                                  'cancelled')),
            outcome TEXT NOT NULL DEFAULT '',
            cancel_reason TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'completed'
                   OR (audience_count IS NOT NULL AND outcome <> '')),
            CHECK (status <> 'cancelled' OR cancel_reason <> ''),
            CHECK (audience_capacity = 0 OR audience_count IS NULL
                   OR audience_count <= audience_capacity)
        );
        CREATE INDEX idx_commission_readings_commission
            ON commission_readings (commission_id, scheduled_at);
        CREATE INDEX idx_commission_readings_venue
            ON commission_readings (venue_id, scheduled_at, status);
        """,
    ),
    (
        70,
        """
        CREATE TABLE residency_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            capacity INTEGER NOT NULL
                CHECK (capacity BETWEEN 1 AND 1000),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            application_deadline_on TEXT NOT NULL,
            default_stipend_cents INTEGER NOT NULL DEFAULT 0
                CHECK (default_stipend_cents BETWEEN 0 AND 100000000),
            default_materials_cents INTEGER NOT NULL DEFAULT 0
                CHECK (default_materials_cents BETWEEN 0 AND 100000000),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'open', 'selecting',
                                  'running', 'completed', 'cancelled')),
            opened_on TEXT,
            selecting_on TEXT,
            running_on TEXT,
            completed_on TEXT,
            cancelled_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on),
            CHECK (application_deadline_on <= starts_on),
            CHECK (status NOT IN ('open', 'selecting', 'running',
                                  'completed')
                   OR opened_on IS NOT NULL),
            CHECK (status NOT IN ('selecting', 'running', 'completed')
                   OR selecting_on IS NOT NULL),
            CHECK (status NOT IN ('running', 'completed')
                   OR running_on IS NOT NULL),
            CHECK (status <> 'completed' OR completed_on IS NOT NULL),
            CHECK (status <> 'cancelled'
                   OR (cancelled_on IS NOT NULL
                       AND cancel_reason <> ''))
        );
        CREATE INDEX idx_residency_programmes_venue
            ON residency_programmes (venue_id, status);
        CREATE INDEX idx_residency_programmes_dates
            ON residency_programmes (starts_on, ends_on, status);

        CREATE TABLE residency_spaces (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'studio'
                CHECK (kind IN ('studio', 'rehearsal_room', 'workshop',
                                'office', 'theatre', 'other')),
            capacity_people INTEGER NOT NULL DEFAULT 1
                CHECK (capacity_people BETWEEN 1 AND 10000),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'retired')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_residency_spaces_venue
            ON residency_spaces (venue_id, status);

        CREATE TABLE residencies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL
                REFERENCES residency_programmes (id),
            artist_name TEXT NOT NULL,
            artist_kind TEXT NOT NULL DEFAULT 'individual'
                CHECK (artist_kind IN ('individual', 'company',
                                       'collective')),
            contact_email TEXT NOT NULL,
            project_title TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'applied'
                CHECK (state IN ('applied', 'shortlisted', 'offered',
                                 'accepted', 'in_residence',
                                 'completed', 'declined', 'withdrawn',
                                 'rejected')),
            applied_on TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            space_id INTEGER REFERENCES residency_spaces (id),
            mentor_person_id INTEGER REFERENCES people (id),
            stipend_cents INTEGER NOT NULL DEFAULT 0
                CHECK (stipend_cents BETWEEN 0 AND 100000000),
            materials_cents INTEGER NOT NULL DEFAULT 0
                CHECK (materials_cents BETWEEN 0 AND 100000000),
            decided_on TEXT,
            decision_reason TEXT NOT NULL DEFAULT '',
            arrived_on TEXT,
            completed_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on),
            CHECK (state NOT IN ('accepted', 'in_residence',
                                 'completed')
                   OR space_id IS NOT NULL),
            CHECK (state NOT IN ('in_residence', 'completed')
                   OR arrived_on IS NOT NULL),
            CHECK (state <> 'completed' OR completed_on IS NOT NULL),
            CHECK (state NOT IN ('declined', 'withdrawn', 'rejected')
                   OR (decided_on IS NOT NULL
                       AND decision_reason <> ''))
        );
        CREATE INDEX idx_residencies_programme
            ON residencies (programme_id, state, starts_on);
        CREATE INDEX idx_residencies_space
            ON residencies (space_id, starts_on, ends_on, state);
        CREATE INDEX idx_residencies_mentor
            ON residencies (mentor_person_id, starts_on, ends_on, state);
        CREATE UNIQUE INDEX idx_residencies_live_application
            ON residencies (programme_id, lower(contact_email),
                            lower(project_title))
            WHERE state NOT IN ('declined', 'withdrawn', 'rejected');

        CREATE TABLE residency_spend (
            id INTEGER PRIMARY KEY,
            residency_id INTEGER NOT NULL REFERENCES residencies (id),
            category TEXT NOT NULL
                CHECK (category IN ('stipend', 'materials')),
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 100000000),
            description TEXT NOT NULL,
            reference TEXT NOT NULL,
            spent_on TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            UNIQUE (residency_id, reference),
            CHECK (reference <> '')
        );
        CREATE INDEX idx_residency_spend_residency
            ON residency_spend (residency_id, category, spent_on);

        CREATE TABLE residency_events (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            residency_id INTEGER NOT NULL REFERENCES residencies (id),
            space_id INTEGER REFERENCES residency_spaces (id),
            kind TEXT NOT NULL DEFAULT 'sharing'
                CHECK (kind IN ('sharing', 'work_in_progress',
                                'open_studio', 'premiere', 'other')),
            title TEXT NOT NULL,
            scheduled_at TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 90
                CHECK (duration_minutes BETWEEN 15 AND 720),
            audience_capacity INTEGER NOT NULL DEFAULT 0
                CHECK (audience_capacity BETWEEN 0 AND 100000),
            audience_count INTEGER
                CHECK (audience_count IS NULL
                       OR audience_count BETWEEN 0 AND 100000),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed',
                                  'cancelled')),
            outcome TEXT NOT NULL DEFAULT '',
            cancel_reason TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'completed'
                   OR (audience_count IS NOT NULL AND outcome <> '')),
            CHECK (status <> 'cancelled' OR cancel_reason <> ''),
            CHECK (audience_capacity = 0 OR audience_count IS NULL
                   OR audience_count <= audience_capacity)
        );
        CREATE INDEX idx_residency_events_residency
            ON residency_events (residency_id, scheduled_at);
        CREATE INDEX idx_residency_events_space
            ON residency_events (space_id, scheduled_at, status);
        """,
    ),
    (
        71,
        """
        CREATE TABLE gov_trustees (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'trustee'
                CHECK (role IN ('chair', 'vice_chair', 'treasurer',
                                'secretary', 'trustee')),
            independent INTEGER NOT NULL DEFAULT 1
                CHECK (independent IN (0, 1)),
            appointed_on TEXT NOT NULL,
            term_ends_on TEXT NOT NULL,
            terms_served INTEGER NOT NULL DEFAULT 1
                CHECK (terms_served BETWEEN 1 AND 20),
            max_terms INTEGER NOT NULL DEFAULT 3
                CHECK (max_terms BETWEEN 1 AND 20),
            status TEXT NOT NULL DEFAULT 'serving'
                CHECK (status IN ('serving', 'retired', 'resigned',
                                  'removed')),
            left_on TEXT,
            leave_reason TEXT NOT NULL DEFAULT '',
            skills TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (term_ends_on > appointed_on),
            CHECK (terms_served <= max_terms),
            CHECK (status = 'serving'
                   OR (left_on IS NOT NULL AND leave_reason <> ''
                       AND left_on >= appointed_on)),
            CHECK (status <> 'serving' OR left_on IS NULL)
        );
        CREATE UNIQUE INDEX idx_gov_trustees_officer
            ON gov_trustees (role)
            WHERE status = 'serving' AND role <> 'trustee';
        CREATE UNIQUE INDEX idx_gov_trustees_serving_email
            ON gov_trustees (lower(email)) WHERE status = 'serving';
        CREATE INDEX idx_gov_trustees_term
            ON gov_trustees (status, term_ends_on);

        CREATE TABLE gov_committees (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'other'
                CHECK (kind IN ('finance', 'audit', 'artistic',
                                'nominations', 'remuneration', 'other')),
            quorum_bp INTEGER NOT NULL DEFAULT 5000
                CHECK (quorum_bp BETWEEN 1 AND 10000),
            quorum_minimum INTEGER NOT NULL DEFAULT 2
                CHECK (quorum_minimum BETWEEN 1 AND 100),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'dissolved')),
            dissolved_on TEXT,
            dissolve_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'dissolved'
                   OR (dissolved_on IS NOT NULL
                       AND dissolve_reason <> ''))
        );

        CREATE TABLE gov_committee_members (
            id INTEGER PRIMARY KEY,
            committee_id INTEGER NOT NULL
                REFERENCES gov_committees (id),
            trustee_id INTEGER NOT NULL REFERENCES gov_trustees (id),
            member_role TEXT NOT NULL DEFAULT 'member'
                CHECK (member_role IN ('chair', 'member')),
            joined_on TEXT NOT NULL,
            left_on TEXT,
            CHECK (left_on IS NULL OR left_on >= joined_on)
        );
        CREATE UNIQUE INDEX idx_gov_members_active
            ON gov_committee_members (committee_id, trustee_id)
            WHERE left_on IS NULL;
        CREATE UNIQUE INDEX idx_gov_members_chair
            ON gov_committee_members (committee_id)
            WHERE left_on IS NULL AND member_role = 'chair';
        CREATE INDEX idx_gov_members_trustee
            ON gov_committee_members (trustee_id, left_on);

        CREATE TABLE gov_meetings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            committee_id INTEGER REFERENCES gov_committees (id),
            title TEXT NOT NULL,
            scheduled_at TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'held', 'cancelled')),
            serving_count INTEGER
                CHECK (serving_count IS NULL
                       OR serving_count BETWEEN 0 AND 1000),
            quorum_required INTEGER
                CHECK (quorum_required IS NULL
                       OR quorum_required BETWEEN 1 AND 1000),
            held_on TEXT,
            minutes_approved_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'held'
                   OR (held_on IS NOT NULL
                       AND serving_count IS NOT NULL
                       AND quorum_required IS NOT NULL)),
            CHECK (status <> 'cancelled' OR cancel_reason <> ''),
            CHECK (minutes_approved_on IS NULL OR status = 'held')
        );
        CREATE INDEX idx_gov_meetings_when
            ON gov_meetings (scheduled_at, status);
        CREATE INDEX idx_gov_meetings_committee
            ON gov_meetings (committee_id, scheduled_at);

        CREATE TABLE gov_attendance (
            id INTEGER PRIMARY KEY,
            meeting_id INTEGER NOT NULL REFERENCES gov_meetings (id),
            trustee_id INTEGER NOT NULL REFERENCES gov_trustees (id),
            attendance TEXT NOT NULL
                CHECK (attendance IN ('present', 'apologies',
                                      'absent')),
            note TEXT NOT NULL DEFAULT '',
            UNIQUE (meeting_id, trustee_id)
        );
        CREATE INDEX idx_gov_attendance_trustee
            ON gov_attendance (trustee_id, attendance);

        CREATE TABLE gov_agenda_items (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            meeting_id INTEGER NOT NULL REFERENCES gov_meetings (id),
            title TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'decision'
                CHECK (kind IN ('decision', 'discussion',
                                'information')),
            counterparty TEXT NOT NULL DEFAULT '',
            proposer_id INTEGER REFERENCES gov_trustees (id),
            seconder_id INTEGER REFERENCES gov_trustees (id),
            special_majority INTEGER NOT NULL DEFAULT 0
                CHECK (special_majority IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'passed', 'rejected',
                                  'deferred', 'withdrawn', 'noted')),
            votes_for INTEGER
                CHECK (votes_for IS NULL
                       OR votes_for BETWEEN 0 AND 1000),
            votes_against INTEGER
                CHECK (votes_against IS NULL
                       OR votes_against BETWEEN 0 AND 1000),
            abstentions INTEGER
                CHECK (abstentions IS NULL
                       OR abstentions BETWEEN 0 AND 1000),
            eligible_voters INTEGER
                CHECK (eligible_voters IS NULL
                       OR eligible_voters BETWEEN 0 AND 1000),
            decided_on TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            CHECK (proposer_id IS NULL OR seconder_id IS NULL
                   OR proposer_id <> seconder_id),
            CHECK (status NOT IN ('passed', 'rejected')
                   OR (proposer_id IS NOT NULL
                       AND seconder_id IS NOT NULL
                       AND votes_for IS NOT NULL
                       AND votes_against IS NOT NULL
                       AND abstentions IS NOT NULL
                       AND eligible_voters IS NOT NULL
                       AND decided_on IS NOT NULL)),
            CHECK (status NOT IN ('deferred', 'withdrawn', 'noted')
                   OR decided_on IS NOT NULL)
        );
        CREATE INDEX idx_gov_agenda_meeting
            ON gov_agenda_items (meeting_id, status);

        CREATE TABLE gov_interests (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            trustee_id INTEGER NOT NULL REFERENCES gov_trustees (id),
            agenda_item_id INTEGER REFERENCES gov_agenda_items (id),
            organisation TEXT NOT NULL,
            nature TEXT NOT NULL,
            declared_on TEXT NOT NULL,
            valid_until_on TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'withdrawn')),
            withdrawn_on TEXT,
            withdraw_reason TEXT NOT NULL DEFAULT '',
            CHECK (valid_until_on IS NULL
                   OR valid_until_on >= declared_on),
            CHECK (status <> 'withdrawn'
                   OR (withdrawn_on IS NOT NULL
                       AND withdraw_reason <> ''))
        );
        CREATE INDEX idx_gov_interests_trustee
            ON gov_interests (trustee_id, status, declared_on);
        CREATE INDEX idx_gov_interests_item
            ON gov_interests (agenda_item_id, status);

        CREATE TABLE gov_filings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL
                CHECK (kind IN ('annual_return', 'annual_accounts',
                                'tax_return', 'trustee_notification')),
            period_ends_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'filed')),
            filed_on TEXT,
            reference TEXT NOT NULL DEFAULT '',
            late_days INTEGER NOT NULL DEFAULT 0
                CHECK (late_days BETWEEN 0 AND 100000),
            penalty_cents INTEGER NOT NULL DEFAULT 0
                CHECK (penalty_cents BETWEEN 0 AND 100000000),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (kind, period_ends_on),
            CHECK (due_on > period_ends_on),
            CHECK (status <> 'filed'
                   OR (filed_on IS NOT NULL AND reference <> '')),
            CHECK (status <> 'pending' OR filed_on IS NULL)
        );
        CREATE INDEX idx_gov_filings_due
            ON gov_filings (status, due_on);

        CREATE TABLE gov_risks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'operational'
                CHECK (category IN ('financial', 'operational',
                                    'compliance', 'reputational',
                                    'safeguarding', 'artistic',
                                    'other')),
            likelihood INTEGER NOT NULL
                CHECK (likelihood BETWEEN 1 AND 5),
            impact INTEGER NOT NULL CHECK (impact BETWEEN 1 AND 5),
            residual_likelihood INTEGER
                CHECK (residual_likelihood IS NULL
                       OR residual_likelihood BETWEEN 1 AND 5),
            residual_impact INTEGER
                CHECK (residual_impact IS NULL
                       OR residual_impact BETWEEN 1 AND 5),
            owner_id INTEGER NOT NULL REFERENCES gov_trustees (id),
            mitigation TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'mitigating', 'accepted',
                                  'closed')),
            review_due_on TEXT NOT NULL,
            last_reviewed_on TEXT,
            closed_on TEXT,
            close_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK ((residual_likelihood IS NULL)
                   = (residual_impact IS NULL)),
            CHECK (status <> 'closed'
                   OR (closed_on IS NOT NULL AND close_reason <> ''))
        );
        CREATE INDEX idx_gov_risks_review
            ON gov_risks (status, review_due_on);
        CREATE INDEX idx_gov_risks_owner
            ON gov_risks (owner_id, status);
        """,
    ),
    (
        72,
        """
        CREATE TABLE parking_lots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            hourly_cents INTEGER NOT NULL
                CHECK (hourly_cents BETWEEN 0 AND 1000000),
            daily_cap_cents INTEGER NOT NULL DEFAULT 0
                CHECK (daily_cap_cents BETWEEN 0 AND 10000000),
            event_flat_cents INTEGER NOT NULL DEFAULT 0
                CHECK (event_flat_cents BETWEEN 0 AND 10000000),
            grace_minutes INTEGER NOT NULL DEFAULT 15
                CHECK (grace_minutes BETWEEN 0 AND 1440),
            max_stay_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (max_stay_minutes BETWEEN 0 AND 525600),
            ev_price_cents INTEGER NOT NULL DEFAULT 0
                CHECK (ev_price_cents BETWEEN 0 AND 1000000),
            idle_fee_cents_per_minute INTEGER NOT NULL DEFAULT 0
                CHECK (idle_fee_cents_per_minute BETWEEN 0 AND 100000),
            idle_grace_minutes INTEGER NOT NULL DEFAULT 15
                CHECK (idle_grace_minutes BETWEEN 0 AND 1440),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_parking_lots_venue
            ON parking_lots (venue_id, status);

        CREATE TABLE parking_capacities (
            lot_id INTEGER NOT NULL REFERENCES parking_lots (id),
            bay_type TEXT NOT NULL
                CHECK (bay_type IN ('standard', 'accessible', 'ev',
                                    'coach', 'staff')),
            capacity INTEGER NOT NULL DEFAULT 0
                CHECK (capacity BETWEEN 0 AND 100000),
            PRIMARY KEY (lot_id, bay_type)
        );

        CREATE TABLE parking_permits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            lot_id INTEGER NOT NULL REFERENCES parking_lots (id),
            plate TEXT NOT NULL,
            holder_name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('staff', 'artist', 'visitor',
                                'accessible')),
            valid_from_on TEXT NOT NULL,
            valid_until_on TEXT NOT NULL,
            discount_bp INTEGER NOT NULL DEFAULT 0
                CHECK (discount_bp BETWEEN 0 AND 10000),
            price_cents INTEGER NOT NULL DEFAULT 0
                CHECK (price_cents BETWEEN 0 AND 10000000),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'revoked')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (valid_until_on >= valid_from_on)
        );
        CREATE INDEX idx_parking_permits_plate
            ON parking_permits (plate, status, valid_until_on);
        CREATE INDEX idx_parking_permits_lot
            ON parking_permits (lot_id, status, valid_until_on);

        CREATE TABLE parking_sessions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            lot_id INTEGER NOT NULL REFERENCES parking_lots (id),
            plate TEXT NOT NULL,
            bay_type TEXT NOT NULL DEFAULT 'standard'
                CHECK (bay_type IN ('standard', 'accessible', 'ev',
                                    'coach', 'staff')),
            permit_id INTEGER REFERENCES parking_permits (id),
            discount_bp INTEGER NOT NULL DEFAULT 0
                CHECK (discount_bp BETWEEN 0 AND 10000),
            entered_at TEXT NOT NULL,
            exited_at TEXT,
            event INTEGER NOT NULL DEFAULT 0 CHECK (event IN (0, 1)),
            event_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed', 'void')),
            minutes INTEGER
                CHECK (minutes IS NULL OR minutes BETWEEN 1 AND 10000000),
            tariff_kind TEXT
                CHECK (tariff_kind IS NULL
                       OR tariff_kind IN ('grace', 'hourly', 'daily_cap',
                                          'event', 'permit')),
            gross_cents INTEGER NOT NULL DEFAULT 0
                CHECK (gross_cents BETWEEN 0 AND 100000000),
            discount_cents INTEGER NOT NULL DEFAULT 0
                CHECK (discount_cents BETWEEN 0 AND 100000000),
            charge_cents INTEGER NOT NULL DEFAULT 0
                CHECK (charge_cents BETWEEN 0 AND 100000000),
            overstay INTEGER NOT NULL DEFAULT 0
                CHECK (overstay IN (0, 1)),
            payment_status TEXT NOT NULL DEFAULT 'unpaid'
                CHECK (payment_status IN ('unpaid', 'paid', 'waived')),
            paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (paid_cents BETWEEN 0 AND 100000000),
            payment_reference TEXT NOT NULL DEFAULT '',
            paid_on TEXT,
            CHECK (exited_at IS NULL OR exited_at > entered_at),
            CHECK (status <> 'closed'
                   OR (exited_at IS NOT NULL AND minutes IS NOT NULL
                       AND tariff_kind IS NOT NULL)),
            CHECK (charge_cents = gross_cents - discount_cents),
            CHECK (payment_status <> 'paid' OR status = 'closed')
        );
        CREATE UNIQUE INDEX idx_parking_sessions_inside
            ON parking_sessions (lot_id, plate) WHERE status = 'open';
        CREATE INDEX idx_parking_sessions_lot
            ON parking_sessions (lot_id, status, bay_type);
        CREATE INDEX idx_parking_sessions_plate
            ON parking_sessions (plate, entered_at);

        CREATE TABLE parking_notices (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            lot_id INTEGER NOT NULL REFERENCES parking_lots (id),
            session_id INTEGER REFERENCES parking_sessions (id),
            plate TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('overstay', 'no_permit',
                                'accessible_misuse', 'unpaid')),
            issued_at TEXT NOT NULL,
            fine_cents INTEGER NOT NULL
                CHECK (fine_cents BETWEEN 1 AND 10000000),
            detail TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'issued'
                CHECK (status IN ('issued', 'appealed', 'upheld',
                                  'cancelled', 'paid', 'escalated')),
            appealed_on TEXT,
            appeal_grounds TEXT NOT NULL DEFAULT '',
            decided_on TEXT,
            decision_reason TEXT NOT NULL DEFAULT '',
            escalated_on TEXT,
            paid_on TEXT,
            paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (paid_cents BETWEEN 0 AND 100000000),
            payment_reference TEXT NOT NULL DEFAULT '',
            CHECK (status NOT IN ('appealed', 'upheld')
                   OR appealed_on IS NOT NULL),
            CHECK (status <> 'cancelled'
                   OR (decided_on IS NOT NULL
                       AND decision_reason <> '')),
            CHECK (status <> 'escalated' OR escalated_on IS NOT NULL),
            CHECK (status <> 'paid'
                   OR (paid_on IS NOT NULL AND payment_reference <> ''))
        );
        CREATE INDEX idx_parking_notices_lot
            ON parking_notices (lot_id, status, issued_at);
        CREATE INDEX idx_parking_notices_plate
            ON parking_notices (plate, status);

        CREATE TABLE ev_charging (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            session_id INTEGER NOT NULL
                REFERENCES parking_sessions (id),
            started_at TEXT NOT NULL,
            completed_at TEXT,
            ended_at TEXT,
            kwh_milli INTEGER NOT NULL DEFAULT 0
                CHECK (kwh_milli BETWEEN 0 AND 10000000),
            price_per_kwh_cents INTEGER NOT NULL
                CHECK (price_per_kwh_cents BETWEEN 0 AND 1000000),
            idle_fee_cents_per_minute INTEGER NOT NULL DEFAULT 0
                CHECK (idle_fee_cents_per_minute BETWEEN 0 AND 100000),
            idle_grace_minutes INTEGER NOT NULL DEFAULT 15
                CHECK (idle_grace_minutes BETWEEN 0 AND 1440),
            energy_cents INTEGER NOT NULL DEFAULT 0
                CHECK (energy_cents BETWEEN 0 AND 100000000),
            idle_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (idle_minutes BETWEEN 0 AND 10000000),
            idle_cents INTEGER NOT NULL DEFAULT 0
                CHECK (idle_cents BETWEEN 0 AND 100000000),
            total_cents INTEGER NOT NULL DEFAULT 0
                CHECK (total_cents BETWEEN 0 AND 100000000),
            status TEXT NOT NULL DEFAULT 'charging'
                CHECK (status IN ('charging', 'completed', 'finished')),
            CHECK (completed_at IS NULL OR completed_at >= started_at),
            CHECK (ended_at IS NULL OR completed_at IS NULL
                   OR ended_at >= completed_at),
            CHECK (status <> 'completed' OR completed_at IS NOT NULL),
            CHECK (status <> 'finished'
                   OR (completed_at IS NOT NULL AND ended_at IS NOT NULL)),
            CHECK (total_cents = 0
                   OR total_cents = energy_cents + idle_cents)
        );
        CREATE INDEX idx_ev_charging_session
            ON ev_charging (session_id, status);
        """,
    ),
    (
        73,
        """
        CREATE TABLE till_sessions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            performance_id INTEGER REFERENCES performances (id),
            operator_name TEXT NOT NULL,
            till_label TEXT NOT NULL,
            business_on TEXT NOT NULL,
            opened_at TEXT NOT NULL,
            closed_at TEXT,
            opening_float_cents INTEGER NOT NULL DEFAULT 0
                CHECK (opening_float_cents BETWEEN 0 AND 100000000),
            variance_threshold_cents INTEGER NOT NULL DEFAULT 500
                CHECK (variance_threshold_cents BETWEEN 0 AND 10000000),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'counted', 'closed', 'void')),
            counted_at TEXT,
            variance_explanation TEXT NOT NULL DEFAULT '',
            signer_name TEXT NOT NULL DEFAULT '',
            signed_off_at TEXT,
            void_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (closed_at IS NULL OR closed_at >= opened_at),
            CHECK (counted_at IS NULL OR counted_at >= opened_at),
            CHECK (status NOT IN ('counted', 'closed')
                   OR counted_at IS NOT NULL),
            CHECK (status <> 'closed' OR closed_at IS NOT NULL),
            CHECK (status <> 'void' OR void_reason <> ''),
            CHECK ((signer_name = '') = (signed_off_at IS NULL))
        );
        CREATE UNIQUE INDEX idx_till_sessions_operator_live
            ON till_sessions (venue_id, operator_name COLLATE NOCASE)
            WHERE status IN ('open', 'counted');
        CREATE UNIQUE INDEX idx_till_sessions_till_live
            ON till_sessions (venue_id, till_label COLLATE NOCASE)
            WHERE status IN ('open', 'counted');
        CREATE INDEX idx_till_sessions_venue
            ON till_sessions (venue_id, status, business_on);
        CREATE INDEX idx_till_sessions_operator
            ON till_sessions (operator_name, business_on);

        CREATE TABLE till_movements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            session_id INTEGER NOT NULL REFERENCES till_sessions (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('pay_in', 'pay_out', 'refund_payout',
                                'safe_drop')),
            tender TEXT NOT NULL DEFAULT 'cash'
                CHECK (tender IN ('cash', 'card', 'voucher', 'other')),
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 100000000),
            reference TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            occurred_at TEXT NOT NULL,
            CHECK (kind <> 'safe_drop' OR tender = 'cash'),
            CHECK (kind NOT IN ('refund_payout', 'safe_drop')
                   OR reference <> '')
        );
        CREATE INDEX idx_till_movements_session
            ON till_movements (session_id, tender, kind);

        CREATE TABLE till_counts (
            session_id INTEGER NOT NULL REFERENCES till_sessions (id),
            tender TEXT NOT NULL
                CHECK (tender IN ('cash', 'card', 'voucher', 'other')),
            counted_cents INTEGER NOT NULL
                CHECK (counted_cents BETWEEN 0 AND 100000000),
            PRIMARY KEY (session_id, tender)
        );

        CREATE TABLE banking_batches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            bank_reference TEXT NOT NULL,
            deposit_on TEXT NOT NULL,
            total_cents INTEGER NOT NULL
                CHECK (total_cents BETWEEN 1 AND 1000000000),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (venue_id, bank_reference)
        );
        CREATE INDEX idx_banking_batches_venue
            ON banking_batches (venue_id, deposit_on);

        CREATE TABLE banking_batch_sessions (
            session_id INTEGER PRIMARY KEY
                REFERENCES till_sessions (id),
            batch_id INTEGER NOT NULL REFERENCES banking_batches (id),
            banked_cents INTEGER NOT NULL
                CHECK (banked_cents BETWEEN 1 AND 100000000),
            retained_float_cents INTEGER NOT NULL
                CHECK (retained_float_cents BETWEEN 0 AND 100000000)
        );
        CREATE INDEX idx_banking_batch_sessions_batch
            ON banking_batch_sessions (batch_id);

        CREATE TABLE card_settlements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            provider TEXT NOT NULL,
            period_from_on TEXT NOT NULL,
            period_to_on TEXT NOT NULL,
            gross_cents INTEGER NOT NULL
                CHECK (gross_cents BETWEEN 0 AND 1000000000),
            fee_bp INTEGER NOT NULL DEFAULT 0
                CHECK (fee_bp BETWEEN 0 AND 10000),
            fee_cents INTEGER NOT NULL
                CHECK (fee_cents BETWEEN 0 AND 1000000000),
            chargeback_cents INTEGER NOT NULL DEFAULT 0
                CHECK (chargeback_cents BETWEEN 0 AND 1000000000),
            net_cents INTEGER NOT NULL
                CHECK (net_cents BETWEEN -1000000000 AND 1000000000),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'settled', 'void')),
            settled_on TEXT,
            settlement_reference TEXT NOT NULL DEFAULT '',
            void_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (period_to_on >= period_from_on),
            CHECK (net_cents = gross_cents - fee_cents - chargeback_cents),
            CHECK (status <> 'settled'
                   OR (settled_on IS NOT NULL
                       AND settlement_reference <> '')),
            CHECK (status <> 'void' OR void_reason <> '')
        );
        CREATE INDEX idx_card_settlements_venue
            ON card_settlements (venue_id, provider, status, period_to_on);

        CREATE TABLE card_chargebacks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            settlement_id INTEGER NOT NULL
                REFERENCES card_settlements (id),
            applied_settlement_id INTEGER
                REFERENCES card_settlements (id),
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 100000000),
            reason TEXT NOT NULL,
            received_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'applied', 'void')),
            void_reason TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'applied'
                   OR applied_settlement_id IS NOT NULL),
            CHECK (status = 'applied'
                   OR applied_settlement_id IS NULL),
            CHECK (status <> 'void' OR void_reason <> '')
        );
        CREATE INDEX idx_card_chargebacks_settlement
            ON card_chargebacks (settlement_id, status);
        CREATE INDEX idx_card_chargebacks_applied
            ON card_chargebacks (applied_settlement_id, status);
        """,
    ),
    (
        74,
        """
        CREATE TABLE security_staff (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            licence_kind TEXT NOT NULL
                CHECK (licence_kind IN ('door_supervisor', 'security_guard',
                                        'cctv_operator', 'event_steward')),
            licence_number TEXT NOT NULL UNIQUE,
            licence_expires_on TEXT NOT NULL,
            agency TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'left')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_security_staff_licence
            ON security_staff (licence_kind, status, licence_expires_on);

        CREATE TABLE door_shifts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'confirmed', 'completed',
                                  'cancelled')),
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_at > starts_at),
            CHECK (status <> 'cancelled' OR cancel_reason <> '')
        );
        CREATE INDEX idx_door_shifts_performance
            ON door_shifts (performance_id, status, starts_at);

        CREATE TABLE door_shift_requirements (
            shift_id INTEGER NOT NULL REFERENCES door_shifts (id),
            licence_kind TEXT NOT NULL
                CHECK (licence_kind IN ('door_supervisor', 'security_guard',
                                        'cctv_operator', 'event_steward')),
            headcount INTEGER NOT NULL
                CHECK (headcount BETWEEN 1 AND 500),
            PRIMARY KEY (shift_id, licence_kind)
        );

        CREATE TABLE door_shift_assignments (
            id INTEGER PRIMARY KEY,
            shift_id INTEGER NOT NULL REFERENCES door_shifts (id),
            staff_id INTEGER NOT NULL REFERENCES security_staff (id),
            role_kind TEXT NOT NULL
                CHECK (role_kind IN ('door_supervisor', 'security_guard',
                                     'cctv_operator', 'event_steward')),
            status TEXT NOT NULL DEFAULT 'assigned'
                CHECK (status IN ('assigned', 'withdrawn', 'attended',
                                  'no_show')),
            UNIQUE (shift_id, staff_id)
        );
        CREATE INDEX idx_door_assignments_staff
            ON door_shift_assignments (staff_id, status);
        CREATE INDEX idx_door_assignments_shift
            ON door_shift_assignments (shift_id, role_kind, status);

        CREATE TABLE patron_incidents (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            performance_id INTEGER REFERENCES performances (id),
            reported_by_id INTEGER REFERENCES security_staff (id),
            occurred_at TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('disorder', 'intoxication', 'filming',
                                'aggression', 'medical_assist', 'trespass',
                                'other')),
            severity TEXT NOT NULL DEFAULT 'low'
                CHECK (severity IN ('low', 'medium', 'high', 'critical')),
            patron_name TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL,
            outcome TEXT NOT NULL
                CHECK (outcome IN ('warned', 'ejected', 'police_called',
                                   'no_action')),
            outcome_reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            closed_on TEXT,
            CHECK (outcome <> 'no_action' OR outcome_reason <> ''),
            CHECK (outcome <> 'ejected' OR patron_name <> ''),
            CHECK (status <> 'closed' OR closed_on IS NOT NULL)
        );
        CREATE INDEX idx_patron_incidents_venue
            ON patron_incidents (venue_id, occurred_at, kind);
        CREATE INDEX idx_patron_incidents_performance
            ON patron_incidents (performance_id, severity);

        CREATE TABLE patron_bans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            incident_id INTEGER REFERENCES patron_incidents (id),
            patron_name TEXT NOT NULL,
            patron_key TEXT NOT NULL,
            reason TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            expires_on TEXT,
            review_on TEXT,
            banned_by TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'lifted')),
            lifted_on TEXT,
            lift_reason TEXT NOT NULL DEFAULT '',
            CHECK (expires_on IS NULL OR expires_on >= starts_on),
            CHECK (expires_on IS NOT NULL OR review_on IS NOT NULL),
            CHECK (review_on IS NULL OR review_on >= starts_on),
            CHECK (status <> 'lifted'
                   OR (lifted_on IS NOT NULL AND lift_reason <> ''))
        );
        CREATE INDEX idx_patron_bans_patron
            ON patron_bans (venue_id, patron_key, status, starts_on);
        CREATE INDEX idx_patron_bans_expiry
            ON patron_bans (status, expires_on, review_on);

        CREATE TABLE ban_appeals (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            ban_id INTEGER NOT NULL REFERENCES patron_bans (id),
            appealed_on TEXT NOT NULL,
            grounds TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'upheld', 'lifted', 'reduced')),
            decided_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decision_reason TEXT NOT NULL DEFAULT '',
            new_expires_on TEXT,
            CHECK (status = 'pending'
                   OR (decided_on IS NOT NULL AND decided_by <> ''
                       AND decision_reason <> '')),
            CHECK (status <> 'reduced' OR new_expires_on IS NOT NULL)
        );
        CREATE UNIQUE INDEX idx_ban_appeals_pending
            ON ban_appeals (ban_id) WHERE status = 'pending';
        CREATE INDEX idx_ban_appeals_ban ON ban_appeals (ban_id, appealed_on);

        CREATE TABLE incident_followups (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            incident_id INTEGER NOT NULL REFERENCES patron_incidents (id),
            action TEXT NOT NULL,
            owner_name TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'done', 'cancelled')),
            completed_on TEXT,
            completion_note TEXT NOT NULL DEFAULT '',
            CHECK (status = 'open'
                   OR (completed_on IS NOT NULL
                       AND completion_note <> ''))
        );
        CREATE INDEX idx_incident_followups_due
            ON incident_followups (status, due_on);
        CREATE INDEX idx_incident_followups_incident
            ON incident_followups (incident_id, status);
        """,
    ),
    (
        75,
        """
        CREATE TABLE pyrotechnicians (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            licence_kind TEXT NOT NULL
                CHECK (licence_kind IN ('trainee', 'operator',
                                        'senior_operator')),
            licence_number TEXT NOT NULL UNIQUE,
            licence_expires_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'left')),
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status = 'active' OR status_reason <> '')
        );
        CREATE INDEX idx_pyrotechnicians_licence
            ON pyrotechnicians (licence_kind, status, licence_expires_on);

        CREATE TABLE pyro_effect_types (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            hazard_class TEXT NOT NULL
                CHECK (hazard_class IN ('1.4S', '1.4G', '1.3G', '1.1G')),
            min_distance_cm INTEGER NOT NULL
                CHECK (min_distance_cm BETWEEN 1 AND 100000),
            unit_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (unit_cost_cents BETWEEN 0 AND 100000000),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_pyro_effects_hazard
            ON pyro_effect_types (hazard_class, status);

        CREATE TABLE pyro_magazines (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            name TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'closed')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_pyro_magazines_venue
            ON pyro_magazines (venue_id, status);

        CREATE TABLE pyro_magazine_capacities (
            magazine_id INTEGER NOT NULL REFERENCES pyro_magazines (id),
            hazard_class TEXT NOT NULL
                CHECK (hazard_class IN ('1.4S', '1.4G', '1.3G', '1.1G')),
            capacity_units INTEGER NOT NULL
                CHECK (capacity_units BETWEEN 1 AND 1000000),
            PRIMARY KEY (magazine_id, hazard_class)
        );

        CREATE TABLE pyro_stock_lots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            magazine_id INTEGER NOT NULL REFERENCES pyro_magazines (id),
            effect_type_id INTEGER NOT NULL
                REFERENCES pyro_effect_types (id),
            quantity_received INTEGER NOT NULL
                CHECK (quantity_received BETWEEN 1 AND 1000000),
            quantity_on_hand INTEGER NOT NULL
                CHECK (quantity_on_hand BETWEEN 0 AND 1000000),
            quantity_quarantined INTEGER NOT NULL DEFAULT 0
                CHECK (quantity_quarantined BETWEEN 0 AND 1000000),
            received_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            supplier TEXT NOT NULL DEFAULT '',
            unit_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (unit_cost_cents BETWEEN 0 AND 100000000),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'quarantined', 'depleted',
                                  'disposed')),
            quarantine_reason TEXT NOT NULL DEFAULT '',
            CHECK (expires_on > received_on),
            CHECK (quantity_on_hand + quantity_quarantined
                   <= quantity_received),
            CHECK (status <> 'quarantined' OR quarantine_reason <> '')
        );
        CREATE INDEX idx_pyro_lots_magazine
            ON pyro_stock_lots (magazine_id, status, expires_on);
        CREATE INDEX idx_pyro_lots_effect
            ON pyro_stock_lots (effect_type_id, status, expires_on);

        CREATE TABLE pyro_firing_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            performance_id INTEGER NOT NULL REFERENCES performances (id),
            pyrotechnician_id INTEGER NOT NULL
                REFERENCES pyrotechnicians (id),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved', 'fired',
                                  'cancelled')),
            created_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT,
            fired_at TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status IN ('draft', 'cancelled')
                   OR (approved_by <> '' AND approved_on IS NOT NULL)),
            CHECK (status <> 'fired' OR fired_at IS NOT NULL),
            CHECK (status <> 'cancelled' OR cancel_reason <> '')
        );
        CREATE UNIQUE INDEX idx_pyro_plans_live_performance
            ON pyro_firing_plans (performance_id)
            WHERE status IN ('draft', 'approved', 'fired');
        CREATE INDEX idx_pyro_plans_technician
            ON pyro_firing_plans (pyrotechnician_id, status);

        CREATE TABLE pyro_firing_cues (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES pyro_firing_plans (id),
            cue_label TEXT NOT NULL,
            effect_type_id INTEGER NOT NULL
                REFERENCES pyro_effect_types (id),
            lot_id INTEGER NOT NULL REFERENCES pyro_stock_lots (id),
            quantity INTEGER NOT NULL
                CHECK (quantity BETWEEN 1 AND 100000),
            distance_cm INTEGER NOT NULL
                CHECK (distance_cm BETWEEN 1 AND 100000),
            position TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'fired', 'misfired',
                                  'partial', 'skipped')),
            fired_quantity INTEGER NOT NULL DEFAULT 0
                CHECK (fired_quantity BETWEEN 0 AND 100000),
            misfire_quantity INTEGER NOT NULL DEFAULT 0
                CHECK (misfire_quantity BETWEEN 0 AND 100000),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (plan_id, cue_label),
            CHECK (fired_quantity + misfire_quantity <= quantity)
        );
        CREATE INDEX idx_pyro_cues_plan ON pyro_firing_cues (plan_id);
        CREATE INDEX idx_pyro_cues_lot ON pyro_firing_cues (lot_id, status);

        CREATE TABLE pyro_stock_events (
            id INTEGER PRIMARY KEY,
            lot_id INTEGER NOT NULL REFERENCES pyro_stock_lots (id),
            plan_id INTEGER REFERENCES pyro_firing_plans (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('receipt', 'fired', 'misfire',
                                'quarantine', 'release', 'disposal')),
            quantity INTEGER NOT NULL
                CHECK (quantity BETWEEN 1 AND 1000000),
            occurred_on TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL
        );
        CREATE INDEX idx_pyro_events_lot
            ON pyro_stock_events (lot_id, kind, occurred_on);
        """,
    ),
    (
        76,
        """
        CREATE TABLE artist_agencies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            contact_email TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'closed')),
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status = 'active' OR status_reason <> '')
        );
        CREATE INDEX idx_artist_agencies_status
            ON artist_agencies (status, name);

        CREATE TABLE artist_agents (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agency_id INTEGER NOT NULL REFERENCES artist_agencies (id),
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'left')),
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status = 'active' OR status_reason <> '')
        );
        CREATE INDEX idx_artist_agents_agency
            ON artist_agents (agency_id, status, name);

        CREATE TABLE representation_agreements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agent_id INTEGER NOT NULL REFERENCES artist_agents (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            scope TEXT NOT NULL
                CHECK (scope IN ('stage', 'screen', 'voice', 'all')),
            exclusive INTEGER NOT NULL DEFAULT 1
                CHECK (exclusive IN (0, 1)),
            commission_bp INTEGER NOT NULL
                CHECK (commission_bp BETWEEN 1 AND 5000),
            vat_bp INTEGER NOT NULL DEFAULT 0
                CHECK (vat_bp BETWEEN 0 AND 10000),
            withholding_bp INTEGER NOT NULL DEFAULT 0
                CHECK (withholding_bp BETWEEN 0 AND 10000),
            starts_on TEXT NOT NULL,
            ends_on TEXT,
            runoff_days INTEGER NOT NULL DEFAULT 180
                CHECK (runoff_days BETWEEN 0 AND 3650),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'terminated')),
            terminated_on TEXT,
            termination_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_on IS NULL OR ends_on >= starts_on),
            CHECK (status <> 'terminated'
                   OR (terminated_on IS NOT NULL
                       AND termination_reason <> ''))
        );
        CREATE INDEX idx_representation_person
            ON representation_agreements (person_id, scope, status, starts_on);
        CREATE INDEX idx_representation_agent
            ON representation_agreements (agent_id, status, ends_on);

        CREATE TABLE agent_engagements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agreement_id INTEGER NOT NULL
                REFERENCES representation_agreements (id),
            title TEXT NOT NULL,
            engager TEXT NOT NULL,
            scope TEXT NOT NULL
                CHECK (scope IN ('stage', 'screen', 'voice')),
            booked_on TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            fee_cents INTEGER NOT NULL
                CHECK (fee_cents BETWEEN 1 AND 1000000000),
            commission_bp INTEGER NOT NULL
                CHECK (commission_bp BETWEEN 1 AND 5000),
            commission_cents INTEGER NOT NULL
                CHECK (commission_cents BETWEEN 0 AND 1000000000),
            vat_cents INTEGER NOT NULL DEFAULT 0
                CHECK (vat_cents BETWEEN 0 AND 1000000000),
            withholding_cents INTEGER NOT NULL DEFAULT 0
                CHECK (withholding_cents BETWEEN 0 AND 1000000000),
            total_due_cents INTEGER NOT NULL
                CHECK (total_due_cents BETWEEN 0 AND 1000000000),
            artist_net_cents INTEGER NOT NULL
                CHECK (artist_net_cents BETWEEN 0 AND 1000000000),
            runoff INTEGER NOT NULL DEFAULT 0 CHECK (runoff IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'booked'
                CHECK (status IN ('booked', 'completed', 'cancelled')),
            completed_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on),
            CHECK (total_due_cents
                   = commission_cents + vat_cents - withholding_cents),
            CHECK (artist_net_cents = fee_cents - commission_cents),
            CHECK (status <> 'completed' OR completed_on IS NOT NULL),
            CHECK (status <> 'cancelled' OR cancel_reason <> '')
        );
        CREATE INDEX idx_agent_engagements_agreement
            ON agent_engagements (agreement_id, status, booked_on);
        CREATE INDEX idx_agent_engagements_booked
            ON agent_engagements (booked_on, status);

        CREATE TABLE commission_statements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agency_id INTEGER NOT NULL REFERENCES artist_agencies (id),
            period_from_on TEXT NOT NULL,
            period_to_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'issued', 'paid', 'void')),
            fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (fee_cents BETWEEN 0 AND 10000000000),
            commission_cents INTEGER NOT NULL DEFAULT 0
                CHECK (commission_cents BETWEEN 0 AND 10000000000),
            vat_cents INTEGER NOT NULL DEFAULT 0
                CHECK (vat_cents BETWEEN 0 AND 10000000000),
            withholding_cents INTEGER NOT NULL DEFAULT 0
                CHECK (withholding_cents BETWEEN 0 AND 10000000000),
            total_due_cents INTEGER NOT NULL DEFAULT 0
                CHECK (total_due_cents BETWEEN 0 AND 10000000000),
            paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (paid_cents BETWEEN 0 AND 10000000000),
            created_by TEXT NOT NULL,
            issued_by TEXT NOT NULL DEFAULT '',
            issued_on TEXT,
            void_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (period_to_on >= period_from_on),
            CHECK (total_due_cents
                   = commission_cents + vat_cents - withholding_cents),
            CHECK (paid_cents <= total_due_cents),
            CHECK (status IN ('draft', 'void')
                   OR (issued_by <> '' AND issued_on IS NOT NULL)),
            CHECK (status <> 'paid' OR paid_cents = total_due_cents),
            CHECK (status <> 'void' OR void_reason <> '')
        );
        CREATE INDEX idx_commission_statements_agency
            ON commission_statements (agency_id, status, period_to_on);

        CREATE TABLE commission_statement_lines (
            statement_id INTEGER NOT NULL
                REFERENCES commission_statements (id),
            engagement_id INTEGER NOT NULL UNIQUE
                REFERENCES agent_engagements (id),
            fee_cents INTEGER NOT NULL,
            commission_cents INTEGER NOT NULL,
            vat_cents INTEGER NOT NULL,
            withholding_cents INTEGER NOT NULL,
            total_due_cents INTEGER NOT NULL,
            PRIMARY KEY (statement_id, engagement_id)
        );
        CREATE INDEX idx_commission_lines_statement
            ON commission_statement_lines (statement_id);

        CREATE TABLE agent_commission_payments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            statement_id INTEGER NOT NULL
                REFERENCES commission_statements (id),
            paid_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 10000000000),
            method TEXT NOT NULL DEFAULT 'transfer'
                CHECK (method IN ('transfer', 'cheque', 'cash', 'other')),
            reference TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_agent_payments_statement
            ON agent_commission_payments (statement_id, paid_on);
        """,
    ),
    (
        77,
        """
        CREATE TABLE taxrelief_productions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL UNIQUE
                REFERENCES productions (id),
            company_name TEXT NOT NULL,
            period_from_on TEXT NOT NULL,
            period_to_on TEXT NOT NULL,
            enhancement_bp INTEGER NOT NULL
                CHECK (enhancement_bp BETWEEN 0 AND 10000),
            relief_rate_bp INTEGER NOT NULL
                CHECK (relief_rate_bp BETWEEN 1 AND 10000),
            surrenderable_loss_cents INTEGER NOT NULL DEFAULT 0
                CHECK (surrenderable_loss_cents
                       BETWEEN 0 AND 10000000000),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'closed')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (period_to_on >= period_from_on)
        );
        CREATE INDEX idx_taxrelief_productions_status
            ON taxrelief_productions (status, period_to_on);

        CREATE TABLE taxrelief_categories (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            qualifying_bp INTEGER NOT NULL
                CHECK (qualifying_bp BETWEEN 0 AND 10000),
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired'))
        );
        CREATE INDEX idx_taxrelief_categories_status
            ON taxrelief_categories (status, name);

        CREATE TABLE taxrelief_expenditure (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            relief_production_id INTEGER NOT NULL
                REFERENCES taxrelief_productions (id),
            category_id INTEGER NOT NULL
                REFERENCES taxrelief_categories (id),
            description TEXT NOT NULL,
            supplier TEXT NOT NULL DEFAULT '',
            spent_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 10000000000),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'void')),
            void_reason TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'void' OR void_reason <> '')
        );
        CREATE INDEX idx_taxrelief_expenditure_production
            ON taxrelief_expenditure
               (relief_production_id, status, spent_on);
        CREATE INDEX idx_taxrelief_expenditure_category
            ON taxrelief_expenditure (category_id, status);

        CREATE TABLE taxrelief_claims (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            relief_production_id INTEGER NOT NULL
                REFERENCES taxrelief_productions (id),
            version INTEGER NOT NULL CHECK (version >= 1),
            supersedes_id INTEGER REFERENCES taxrelief_claims (id),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'submitted', 'accepted',
                                  'paid', 'rejected', 'superseded',
                                  'withdrawn')),
            total_spend_cents INTEGER NOT NULL DEFAULT 0
                CHECK (total_spend_cents BETWEEN 0 AND 100000000000),
            qualifying_spend_cents INTEGER NOT NULL DEFAULT 0
                CHECK (qualifying_spend_cents
                       BETWEEN 0 AND 100000000000),
            enhanced_deduction_cents INTEGER NOT NULL DEFAULT 0
                CHECK (enhanced_deduction_cents
                       BETWEEN 0 AND 200000000000),
            surrenderable_cents INTEGER NOT NULL DEFAULT 0
                CHECK (surrenderable_cents BETWEEN 0 AND 10000000000),
            relief_cents INTEGER NOT NULL DEFAULT 0
                CHECK (relief_cents BETWEEN 0 AND 10000000000),
            created_by TEXT NOT NULL,
            submitted_by TEXT NOT NULL DEFAULT '',
            submitted_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT,
            decision_reason TEXT NOT NULL DEFAULT '',
            paid_on TEXT,
            paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (paid_cents BETWEEN 0 AND 10000000000),
            payment_reference TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (relief_production_id, version),
            CHECK (qualifying_spend_cents <= total_spend_cents),
            CHECK (surrenderable_cents <= enhanced_deduction_cents),
            CHECK (status IN ('draft', 'withdrawn')
                   OR (submitted_by <> '' AND submitted_on IS NOT NULL)),
            CHECK (status NOT IN ('accepted', 'paid', 'rejected')
                   OR (decided_by <> '' AND decided_on IS NOT NULL)),
            CHECK (status <> 'rejected' OR decision_reason <> ''),
            CHECK (status <> 'paid'
                   OR (paid_on IS NOT NULL AND paid_cents = relief_cents
                       AND payment_reference <> ''))
        );
        CREATE UNIQUE INDEX idx_taxrelief_claims_draft
            ON taxrelief_claims (relief_production_id)
            WHERE status = 'draft';
        CREATE INDEX idx_taxrelief_claims_production
            ON taxrelief_claims (relief_production_id, version);
        CREATE INDEX idx_taxrelief_claims_status
            ON taxrelief_claims (status, submitted_on);

        CREATE TABLE taxrelief_claim_lines (
            claim_id INTEGER NOT NULL REFERENCES taxrelief_claims (id),
            expenditure_id INTEGER NOT NULL
                REFERENCES taxrelief_expenditure (id),
            category_code TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            qualifying_bp INTEGER NOT NULL
                CHECK (qualifying_bp BETWEEN 0 AND 10000),
            qualifying_cents INTEGER NOT NULL,
            PRIMARY KEY (claim_id, expenditure_id)
        );
        CREATE INDEX idx_taxrelief_claim_lines_claim
            ON taxrelief_claim_lines (claim_id);
        """,
    ),
    (
        78,
        """
        CREATE TABLE settlement_agreements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            company_name TEXT NOT NULL,
            contact_email TEXT NOT NULL DEFAULT '',
            run_from_on TEXT NOT NULL,
            run_to_on TEXT NOT NULL,
            guarantee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (guarantee_cents BETWEEN 0 AND 10000000000),
            company_bp INTEGER NOT NULL
                CHECK (company_bp BETWEEN 1 AND 10000),
            vat_bp INTEGER NOT NULL DEFAULT 0
                CHECK (vat_bp BETWEEN 0 AND 10000),
            card_fee_bp INTEGER NOT NULL DEFAULT 0
                CHECK (card_fee_bp BETWEEN 0 AND 10000),
            levy_bp INTEGER NOT NULL DEFAULT 0
                CHECK (levy_bp BETWEEN 0 AND 10000),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'closed')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (run_to_on >= run_from_on),
            CHECK (vat_bp + card_fee_bp + levy_bp <= 10000)
        );
        CREATE INDEX idx_settlement_agreements_production
            ON settlement_agreements (production_id, status);
        CREATE INDEX idx_settlement_agreements_status
            ON settlement_agreements (status, run_to_on);

        CREATE TABLE settlement_statements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agreement_id INTEGER NOT NULL
                REFERENCES settlement_agreements (id),
            period_from_on TEXT NOT NULL,
            period_to_on TEXT NOT NULL,
            performances INTEGER NOT NULL CHECK (performances >= 1),
            gross_cents INTEGER NOT NULL
                CHECK (gross_cents BETWEEN 0 AND 100000000000),
            vat_cents INTEGER NOT NULL DEFAULT 0 CHECK (vat_cents >= 0),
            card_fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (card_fee_cents >= 0),
            levy_cents INTEGER NOT NULL DEFAULT 0 CHECK (levy_cents >= 0),
            net_cents INTEGER NOT NULL DEFAULT 0 CHECK (net_cents >= 0),
            split_share_cents INTEGER NOT NULL DEFAULT 0
                CHECK (split_share_cents >= 0),
            guarantee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (guarantee_cents >= 0),
            company_share_cents INTEGER NOT NULL DEFAULT 0
                CHECK (company_share_cents >= 0),
            contra_cents INTEGER NOT NULL DEFAULT 0
                CHECK (contra_cents >= 0),
            payable_cents INTEGER NOT NULL DEFAULT 0,
            guarantee_applied INTEGER NOT NULL DEFAULT 0
                CHECK (guarantee_applied IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'issued', 'agreed',
                                  'disputed', 'paid', 'withdrawn')),
            created_by TEXT NOT NULL,
            issued_by TEXT NOT NULL DEFAULT '',
            issued_on TEXT,
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT,
            dispute_reason TEXT NOT NULL DEFAULT '',
            paid_on TEXT,
            paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (paid_cents BETWEEN 0 AND 100000000000),
            payment_reference TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (period_to_on >= period_from_on),
            CHECK (net_cents = gross_cents - vat_cents
                   - card_fee_cents - levy_cents),
            CHECK (company_share_cents
                   = MAX(guarantee_cents, split_share_cents)),
            CHECK (payable_cents = company_share_cents - contra_cents),
            CHECK (status IN ('draft', 'withdrawn')
                   OR (issued_by <> '' AND issued_on IS NOT NULL)),
            CHECK (status NOT IN ('agreed', 'disputed', 'paid')
                   OR (decided_by <> '' AND decided_on IS NOT NULL)),
            CHECK (status <> 'disputed' OR dispute_reason <> ''),
            CHECK (status <> 'paid'
                   OR (paid_on IS NOT NULL
                       AND paid_cents = payable_cents
                       AND payable_cents >= 0
                       AND payment_reference <> ''))
        );
        CREATE INDEX idx_settlement_statements_agreement
            ON settlement_statements (agreement_id, period_from_on);
        CREATE INDEX idx_settlement_statements_status
            ON settlement_statements (status, period_to_on);

        CREATE TABLE settlement_contra_lines (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            statement_id INTEGER NOT NULL
                REFERENCES settlement_statements (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('staffing', 'equipment', 'marketing',
                                'other')),
            description TEXT NOT NULL,
            amount_cents INTEGER NOT NULL
                CHECK (amount_cents BETWEEN 1 AND 10000000000),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'void')),
            void_reason TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'void' OR void_reason <> '')
        );
        CREATE INDEX idx_settlement_contra_statement
            ON settlement_contra_lines (statement_id, status);
        """,
    ),
    (
        79,
        """
        CREATE TABLE child_performers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            date_of_birth TEXT NOT NULL,
            guardian_name TEXT NOT NULL DEFAULT '',
            guardian_contact TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive'))
        );
        CREATE INDEX idx_child_performers_status
            ON child_performers (status, name);

        CREATE TABLE child_licences (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            child_id INTEGER NOT NULL REFERENCES child_performers (id),
            authority TEXT NOT NULL,
            licence_number TEXT NOT NULL,
            valid_from_on TEXT NOT NULL,
            valid_to_on TEXT NOT NULL,
            max_minutes_per_day INTEGER NOT NULL
                CHECK (max_minutes_per_day BETWEEN 30 AND 720),
            max_days_per_week INTEGER NOT NULL
                CHECK (max_days_per_week BETWEEN 1 AND 7),
            conditions TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'revoked')),
            CHECK (valid_to_on >= valid_from_on)
        );
        CREATE INDEX idx_child_licences_child
            ON child_licences (child_id, status, valid_from_on);
        CREATE INDEX idx_child_licences_expiry
            ON child_licences (status, valid_to_on);

        CREATE TABLE child_chaperones (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            licence_number TEXT NOT NULL,
            valid_from_on TEXT NOT NULL,
            valid_to_on TEXT NOT NULL,
            max_children INTEGER NOT NULL DEFAULT 12
                CHECK (max_children BETWEEN 1 AND 12),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'retired')),
            CHECK (valid_to_on >= valid_from_on)
        );
        CREATE INDEX idx_child_chaperones_status
            ON child_chaperones (status, valid_to_on);

        CREATE TABLE child_assignments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            child_id INTEGER NOT NULL REFERENCES child_performers (id),
            licence_id INTEGER NOT NULL REFERENCES child_licences (id),
            chaperone_id INTEGER NOT NULL REFERENCES child_chaperones (id),
            production_id INTEGER NOT NULL REFERENCES productions (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('performance', 'rehearsal')),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'no_show',
                                  'cancelled')),
            signed_in_at TEXT,
            signed_out_at TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            CHECK (ends_at > starts_at),
            CHECK (substr(starts_at, 1, 10) = substr(ends_at, 1, 10)),
            CHECK (signed_out_at IS NULL OR signed_in_at IS NOT NULL),
            CHECK (signed_out_at IS NULL OR signed_out_at > signed_in_at),
            CHECK (status <> 'completed'
                   OR (signed_in_at IS NOT NULL
                       AND signed_out_at IS NOT NULL)),
            CHECK (status <> 'no_show' OR signed_in_at IS NULL)
        );
        CREATE INDEX idx_child_assignments_child
            ON child_assignments (child_id, status, starts_at);
        CREATE INDEX idx_child_assignments_chaperone
            ON child_assignments (chaperone_id, status, starts_at);
        CREATE INDEX idx_child_assignments_production
            ON child_assignments (production_id, starts_at);
        """,
    ),
    (
        80,
        """
        CREATE TABLE rf_licences (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            holder TEXT NOT NULL,
            authority TEXT NOT NULL,
            licence_number TEXT NOT NULL,
            band_low_khz INTEGER NOT NULL
                CHECK (band_low_khz BETWEEN 1000 AND 6000000),
            band_high_khz INTEGER NOT NULL
                CHECK (band_high_khz BETWEEN 1000 AND 6000000),
            valid_from_on TEXT NOT NULL,
            valid_to_on TEXT NOT NULL,
            max_channels INTEGER NOT NULL
                CHECK (max_channels BETWEEN 1 AND 512),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'revoked')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (band_high_khz > band_low_khz),
            CHECK (valid_to_on >= valid_from_on),
            UNIQUE (authority, licence_number)
        );
        CREATE INDEX idx_rf_licences_status
            ON rf_licences (status, valid_to_on);
        CREATE INDEX idx_rf_licences_band
            ON rf_licences (band_low_khz, band_high_khz);

        CREATE TABLE rf_channels (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            licence_id INTEGER NOT NULL REFERENCES rf_licences (id),
            frequency_khz INTEGER NOT NULL
                CHECK (frequency_khz BETWEEN 1000 AND 6000000),
            label TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'active', 'retired'))
        );
        CREATE INDEX idx_rf_channels_licence
            ON rf_channels (licence_id, status, frequency_khz);

        CREATE TABLE rf_devices (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL
                CHECK (kind IN ('bodypack', 'handheld', 'iem', 'comms')),
            serial TEXT NOT NULL UNIQUE,
            battery_type TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'available'
                CHECK (status IN ('available', 'in_service', 'faulty',
                                  'retired')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_rf_devices_status
            ON rf_devices (status, kind);

        CREATE TABLE rf_assignments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            device_id INTEGER NOT NULL REFERENCES rf_devices (id),
            channel_id INTEGER NOT NULL REFERENCES rf_channels (id),
            production_id INTEGER NOT NULL REFERENCES productions (id),
            wearer TEXT NOT NULL,
            role_label TEXT NOT NULL DEFAULT '',
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'no_show',
                                  'cancelled')),
            cancel_reason TEXT NOT NULL DEFAULT '',
            closed_at TEXT,
            CHECK (ends_at > starts_at),
            CHECK (status NOT IN ('completed', 'no_show')
                   OR closed_at IS NOT NULL),
            CHECK (status NOT IN ('scheduled', 'cancelled')
                   OR closed_at IS NULL)
        );
        CREATE INDEX idx_rf_assignments_device
            ON rf_assignments (device_id, status, starts_at);
        CREATE INDEX idx_rf_assignments_channel
            ON rf_assignments (channel_id, status, starts_at);
        CREATE INDEX idx_rf_assignments_production
            ON rf_assignments (production_id, status, starts_at);

        CREATE TABLE rf_incidents (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            channel_id INTEGER NOT NULL REFERENCES rf_channels (id),
            assignment_id INTEGER REFERENCES rf_assignments (id),
            severity TEXT NOT NULL
                CHECK (severity IN ('low', 'medium', 'high', 'critical')),
            description TEXT NOT NULL,
            reported_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'investigating', 'resolved')),
            resolution TEXT NOT NULL DEFAULT '',
            resolved_at TEXT,
            CHECK (status <> 'resolved'
                   OR (resolution <> '' AND resolved_at IS NOT NULL
                       AND resolved_at >= reported_at)),
            CHECK (status = 'resolved'
                   OR (resolution = '' AND resolved_at IS NULL))
        );
        CREATE INDEX idx_rf_incidents_channel
            ON rf_incidents (channel_id, status, reported_at);
        CREATE INDEX idx_rf_incidents_status
            ON rf_incidents (status, severity, reported_at);
        """,
    ),
    (
        81,
        """
        CREATE TABLE contractor_companies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            trade TEXT NOT NULL
                CHECK (trade IN ('electrical', 'mechanical', 'building',
                                 'rigging', 'scenic', 'cleaning',
                                 'catering', 'security', 'other')),
            contact_name TEXT NOT NULL DEFAULT '',
            contact_email TEXT NOT NULL DEFAULT '',
            contact_phone TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'approved'
                CHECK (status IN ('approved', 'suspended', 'removed')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_contractor_companies_status
            ON contractor_companies (status, trade);

        CREATE TABLE contractor_documents (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            company_id INTEGER NOT NULL
                REFERENCES contractor_companies (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('public_liability_insurance',
                                'employers_liability', 'risk_assessment',
                                'method_statement', 'licence')),
            reference TEXT NOT NULL,
            valid_from_on TEXT NOT NULL,
            valid_to_on TEXT NOT NULL,
            coverage_cents INTEGER NOT NULL DEFAULT 0
                CHECK (coverage_cents BETWEEN 0 AND 10000000000),
            status TEXT NOT NULL DEFAULT 'current'
                CHECK (status IN ('current', 'superseded')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (valid_to_on >= valid_from_on),
            CHECK ((kind IN ('public_liability_insurance',
                             'employers_liability')
                    AND coverage_cents > 0)
                   OR (kind NOT IN ('public_liability_insurance',
                                    'employers_liability')
                       AND coverage_cents = 0))
        );
        CREATE INDEX idx_contractor_documents_company
            ON contractor_documents (company_id, kind, status);
        CREATE INDEX idx_contractor_documents_expiry
            ON contractor_documents (status, valid_to_on);

        CREATE TABLE contractor_workers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            company_id INTEGER NOT NULL
                REFERENCES contractor_companies (id),
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT '',
            card_number TEXT NOT NULL DEFAULT '',
            card_expires_on TEXT,
            induction_on TEXT,
            induction_expires_on TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'left')),
            CHECK ((card_number = '' AND card_expires_on IS NULL)
                   OR (card_number <> '' AND card_expires_on IS NOT NULL)),
            CHECK ((induction_on IS NULL
                    AND induction_expires_on IS NULL)
                   OR (induction_on IS NOT NULL
                       AND induction_expires_on IS NOT NULL
                       AND induction_expires_on > induction_on))
        );
        CREATE INDEX idx_contractor_workers_company
            ON contractor_workers (company_id, status, name);
        CREATE INDEX idx_contractor_workers_induction
            ON contractor_workers (status, induction_expires_on);

        CREATE TABLE contractor_permits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            company_id INTEGER NOT NULL
                REFERENCES contractor_companies (id),
            area TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('hot_works', 'working_at_height',
                                'electrical', 'confined_space',
                                'general')),
            description TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            isolations TEXT NOT NULL DEFAULT '',
            precautions TEXT NOT NULL DEFAULT '',
            fire_watch_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (fire_watch_minutes BETWEEN 0 AND 480),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'issued', 'active',
                                  'completed', 'cancelled', 'expired')),
            issued_at TEXT,
            issued_by TEXT NOT NULL DEFAULT '',
            completed_at TEXT,
            actual_ends_at TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            CHECK (ends_at > starts_at),
            CHECK ((kind = 'hot_works' AND fire_watch_minutes >= 30)
                   OR (kind <> 'hot_works' AND fire_watch_minutes = 0)),
            CHECK (status IN ('draft', 'cancelled')
                   OR issued_at IS NOT NULL),
            CHECK (status <> 'completed'
                   OR (completed_at IS NOT NULL
                       AND actual_ends_at IS NOT NULL
                       AND completed_at >= actual_ends_at)),
            CHECK (status = 'completed'
                   OR (completed_at IS NULL AND actual_ends_at IS NULL))
        );
        CREATE INDEX idx_contractor_permits_company
            ON contractor_permits (company_id, status, starts_at);
        CREATE INDEX idx_contractor_permits_area
            ON contractor_permits (area, status, starts_at);
        CREATE INDEX idx_contractor_permits_window
            ON contractor_permits (status, starts_at, ends_at);

        CREATE TABLE contractor_permit_workers (
            id INTEGER PRIMARY KEY,
            permit_id INTEGER NOT NULL
                REFERENCES contractor_permits (id),
            worker_id INTEGER NOT NULL
                REFERENCES contractor_workers (id),
            attendance TEXT NOT NULL DEFAULT 'named'
                CHECK (attendance IN ('named', 'signed_in',
                                      'signed_out', 'no_show')),
            signed_in_at TEXT,
            signed_out_at TEXT,
            UNIQUE (permit_id, worker_id),
            CHECK (attendance <> 'named'
                   OR (signed_in_at IS NULL AND signed_out_at IS NULL)),
            CHECK (attendance <> 'signed_in'
                   OR (signed_in_at IS NOT NULL
                       AND signed_out_at IS NULL)),
            CHECK (attendance <> 'signed_out'
                   OR (signed_in_at IS NOT NULL
                       AND signed_out_at IS NOT NULL
                       AND signed_out_at > signed_in_at)),
            CHECK (attendance <> 'no_show'
                   OR (signed_in_at IS NULL AND signed_out_at IS NULL))
        );
        CREATE INDEX idx_contractor_permit_workers_permit
            ON contractor_permit_workers (permit_id, attendance);
        CREATE INDEX idx_contractor_permit_workers_worker
            ON contractor_permit_workers (worker_id, attendance);
        """,
    ),
    (
        82,
        """
        CREATE TABLE working_rules (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            turnaround_minutes INTEGER NOT NULL DEFAULT 660
                CHECK (turnaround_minutes BETWEEN 0 AND 2880),
            meal_after_minutes INTEGER NOT NULL DEFAULT 300
                CHECK (meal_after_minutes BETWEEN 60 AND 960),
            meal_break_minutes INTEGER NOT NULL DEFAULT 30
                CHECK (meal_break_minutes BETWEEN 5 AND 240),
            meal_penalty_cents INTEGER NOT NULL DEFAULT 2500
                CHECK (meal_penalty_cents >= 0),
            daily_contracted_minutes INTEGER NOT NULL DEFAULT 480
                CHECK (daily_contracted_minutes BETWEEN 60 AND 1440),
            weekly_contracted_minutes INTEGER NOT NULL DEFAULT 2400
                CHECK (weekly_contracted_minutes BETWEEN 60 AND 10080),
            overtime_multiplier_bp INTEGER NOT NULL DEFAULT 15000
                CHECK (overtime_multiplier_bp BETWEEN 10000 AND 40000),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (weekly_contracted_minutes >= daily_contracted_minutes)
        );

        CREATE TABLE call_terms (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            person_id INTEGER NOT NULL REFERENCES people (id),
            production_id INTEGER REFERENCES productions (id),
            rule_id INTEGER NOT NULL REFERENCES working_rules (id),
            hourly_rate_cents INTEGER NOT NULL
                CHECK (hourly_rate_cents >= 0),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'ended')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_on >= starts_on)
        );
        CREATE INDEX idx_call_terms_person
            ON call_terms (person_id, status, starts_on, ends_on);
        CREATE INDEX idx_call_terms_production
            ON call_terms (production_id, status);

        CREATE TABLE call_sheets (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            sheet_date TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'issued', 'cancelled')),
            revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
            issued_at TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'issued' OR issued_at IS NOT NULL),
            CHECK (status <> 'cancelled' OR cancel_reason <> '')
        );
        CREATE INDEX idx_call_sheets_production
            ON call_sheets (production_id, sheet_date, status);
        CREATE INDEX idx_call_sheets_date
            ON call_sheets (sheet_date, status);

        CREATE TABLE production_calls (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            sheet_id INTEGER NOT NULL REFERENCES call_sheets (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('rehearsal', 'performance', 'fitting',
                                'travel', 'tech', 'other')),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'cancelled',
                                  'no_show')),
            meal_break_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (meal_break_minutes BETWEEN 0 AND 480),
            meal_break_starts_at TEXT,
            turnaround_waiver_reason TEXT NOT NULL DEFAULT '',
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_at > starts_at),
            CHECK (meal_break_minutes = 0
                   OR meal_break_starts_at IS NOT NULL),
            CHECK (meal_break_starts_at IS NULL
                   OR (meal_break_starts_at >= starts_at
                       AND meal_break_starts_at < ends_at)),
            CHECK (status <> 'cancelled' OR cancel_reason <> '')
        );
        CREATE INDEX idx_production_calls_sheet
            ON production_calls (sheet_id, status, starts_at);
        CREATE INDEX idx_production_calls_person
            ON production_calls (person_id, status, starts_at, ends_at);

        CREATE TABLE call_acknowledgements (
            id INTEGER PRIMARY KEY,
            sheet_id INTEGER NOT NULL REFERENCES call_sheets (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            revision INTEGER NOT NULL CHECK (revision >= 1),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'acknowledged')),
            acknowledged_at TEXT,
            UNIQUE (sheet_id, person_id, revision),
            CHECK (status <> 'acknowledged'
                   OR acknowledged_at IS NOT NULL),
            CHECK (status <> 'pending' OR acknowledged_at IS NULL)
        );
        CREATE INDEX idx_call_acknowledgements_sheet
            ON call_acknowledgements (sheet_id, revision, status);
        CREATE INDEX idx_call_acknowledgements_person
            ON call_acknowledgements (person_id, status);
        """,
    ),
    (
        83,
        """
        CREATE TABLE makeup_ops_designs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            role_id INTEGER REFERENCES roles (id),
            character_name TEXT NOT NULL,
            designer_person_id INTEGER REFERENCES people (id),
            application_minutes INTEGER NOT NULL
                CHECK (application_minutes BETWEEN 1 AND 480),
            removal_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (removal_minutes BETWEEN 0 AND 480),
            prosthetic INTEGER NOT NULL DEFAULT 0
                CHECK (prosthetic IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved', 'archived')),
            approved_by TEXT NOT NULL DEFAULT '',
            allergen_notes TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'approved' OR approved_by <> '')
        );
        CREATE INDEX idx_makeup_ops_designs_production
            ON makeup_ops_designs (production_id, status);

        CREATE TABLE makeup_ops_products (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('foundation', 'powder', 'paint',
                                    'adhesive', 'remover',
                                    'prosthetic_material', 'single_use',
                                    'other')),
            unit TEXT NOT NULL DEFAULT 'unit',
            requires_patch_test INTEGER NOT NULL DEFAULT 0
                CHECK (requires_patch_test IN (0, 1)),
            single_use INTEGER NOT NULL DEFAULT 0
                CHECK (single_use IN (0, 1)),
            reorder_level INTEGER NOT NULL DEFAULT 0
                CHECK (reorder_level >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'discontinued')),
            notes TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE makeup_ops_batches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            product_id INTEGER NOT NULL REFERENCES makeup_ops_products (id),
            lot TEXT NOT NULL,
            received_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            quantity_on_hand INTEGER NOT NULL DEFAULT 0
                CHECK (quantity_on_hand >= 0),
            unit_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (unit_cost_cents >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'quarantined', 'discarded')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (expires_on >= received_on),
            UNIQUE (product_id, lot)
        );
        CREATE INDEX idx_makeup_ops_batches_product
            ON makeup_ops_batches (product_id, status, expires_on);
        CREATE INDEX idx_makeup_ops_batches_expiry
            ON makeup_ops_batches (status, expires_on);

        CREATE TABLE makeup_ops_patch_tests (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            person_id INTEGER NOT NULL REFERENCES people (id),
            product_id INTEGER NOT NULL REFERENCES makeup_ops_products (id),
            tested_on TEXT NOT NULL,
            result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
            valid_days INTEGER NOT NULL DEFAULT 180
                CHECK (valid_days BETWEEN 1 AND 730),
            expires_on TEXT NOT NULL,
            tester TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (expires_on >= tested_on)
        );
        CREATE INDEX idx_makeup_ops_patch_tests_person
            ON makeup_ops_patch_tests (person_id, product_id, tested_on);

        CREATE TABLE makeup_ops_sessions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            performance_id INTEGER REFERENCES performances (id),
            design_id INTEGER REFERENCES makeup_ops_designs (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            artist_id INTEGER NOT NULL REFERENCES people (id),
            chair TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'in_progress', 'completed',
                                  'cancelled', 'no_show')),
            started_at TEXT,
            completed_at TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_at > starts_at),
            CHECK (person_id <> artist_id),
            CHECK (status <> 'cancelled' OR cancel_reason <> ''),
            CHECK (status NOT IN ('in_progress', 'completed')
                   OR started_at IS NOT NULL),
            CHECK (status <> 'completed' OR completed_at IS NOT NULL)
        );
        CREATE INDEX idx_makeup_ops_sessions_production
            ON makeup_ops_sessions (production_id, status, starts_at);
        CREATE INDEX idx_makeup_ops_sessions_performance
            ON makeup_ops_sessions (performance_id, starts_at);
        CREATE INDEX idx_makeup_ops_sessions_artist
            ON makeup_ops_sessions (artist_id, status, starts_at);
        CREATE INDEX idx_makeup_ops_sessions_person
            ON makeup_ops_sessions (person_id, status, starts_at);

        CREATE TABLE makeup_ops_applications (
            id INTEGER PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES makeup_ops_sessions (id),
            product_id INTEGER NOT NULL REFERENCES makeup_ops_products (id),
            batch_id INTEGER NOT NULL REFERENCES makeup_ops_batches (id),
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            returned_quantity INTEGER NOT NULL DEFAULT 0
                CHECK (returned_quantity >= 0),
            unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents >= 0),
            applied_at TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            CHECK (returned_quantity <= quantity)
        );
        CREATE INDEX idx_makeup_ops_applications_session
            ON makeup_ops_applications (session_id);
        CREATE INDEX idx_makeup_ops_applications_batch
            ON makeup_ops_applications (batch_id);

        CREATE TABLE makeup_ops_tools (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('brush', 'sponge', 'applicator', 'palette',
                                'airbrush', 'other')),
            single_use INTEGER NOT NULL DEFAULT 0
                CHECK (single_use IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'clean'
                CHECK (status IN ('clean', 'in_use', 'dirty', 'discarded',
                                  'retired')),
            last_cleaned_at TEXT,
            uses INTEGER NOT NULL DEFAULT 0 CHECK (uses >= 0),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_makeup_ops_tools_status ON makeup_ops_tools (status, kind);

        CREATE TABLE makeup_ops_tool_checkouts (
            id INTEGER PRIMARY KEY,
            tool_id INTEGER NOT NULL REFERENCES makeup_ops_tools (id),
            session_id INTEGER NOT NULL REFERENCES makeup_ops_sessions (id),
            checked_out_at TEXT NOT NULL,
            returned_at TEXT,
            CHECK (returned_at IS NULL OR returned_at >= checked_out_at)
        );
        CREATE INDEX idx_makeup_ops_tool_checkouts_tool
            ON makeup_ops_tool_checkouts (tool_id, returned_at);
        CREATE INDEX idx_makeup_ops_tool_checkouts_session
            ON makeup_ops_tool_checkouts (session_id, returned_at);

        CREATE TABLE makeup_ops_cleaning_log (
            id INTEGER PRIMARY KEY,
            tool_id INTEGER NOT NULL REFERENCES makeup_ops_tools (id),
            cleaned_at TEXT NOT NULL,
            method TEXT NOT NULL,
            result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
            cleaned_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_makeup_ops_cleaning_log_tool
            ON makeup_ops_cleaning_log (tool_id, cleaned_at);

        CREATE TABLE makeup_ops_quick_changes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            performance_id INTEGER REFERENCES performances (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            from_label TEXT NOT NULL,
            to_label TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            available_seconds INTEGER NOT NULL
                CHECK (available_seconds BETWEEN 1 AND 7200),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'verified', 'cancelled')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_makeup_ops_quick_changes_production
            ON makeup_ops_quick_changes (production_id, status, starts_at);
        CREATE INDEX idx_makeup_ops_quick_changes_person
            ON makeup_ops_quick_changes (person_id, status, starts_at);

        CREATE TABLE makeup_ops_quick_change_steps (
            id INTEGER PRIMARY KEY,
            change_id INTEGER NOT NULL
                REFERENCES makeup_ops_quick_changes (id),
            sequence INTEGER NOT NULL CHECK (sequence >= 1),
            description TEXT NOT NULL,
            seconds INTEGER NOT NULL CHECK (seconds BETWEEN 1 AND 3600),
            artist_id INTEGER REFERENCES people (id),
            UNIQUE (change_id, sequence)
        );
        CREATE INDEX idx_makeup_ops_quick_change_steps_change
            ON makeup_ops_quick_change_steps (change_id, sequence);
        CREATE INDEX idx_makeup_ops_quick_change_steps_artist
            ON makeup_ops_quick_change_steps (artist_id);
        """,
    ),
    (
        84,
        """
        CREATE TABLE intimacy_scenes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            title TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('kiss', 'embrace', 'simulated_sex', 'nudity',
                                'intimate_violence', 'other')),
            act_scene TEXT NOT NULL DEFAULT '',
            coordinator_person_id INTEGER REFERENCES people (id),
            nudity_level TEXT NOT NULL DEFAULT 'none'
                CHECK (nudity_level IN ('none', 'partial', 'full')),
            closed_rehearsal INTEGER NOT NULL DEFAULT 1
                CHECK (closed_rehearsal IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'assessed', 'choreographed',
                                  'approved', 'retired')),
            approved_by TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'approved' OR approved_by <> '')
        );
        CREATE INDEX idx_intimacy_scenes_production
            ON intimacy_scenes (production_id, status);
        CREATE INDEX idx_intimacy_scenes_coordinator
            ON intimacy_scenes (coordinator_person_id, status);
        CREATE INDEX idx_intimacy_scenes_status
            ON intimacy_scenes (status, kind);

        CREATE TABLE intimacy_participants (
            id INTEGER PRIMARY KEY,
            scene_id INTEGER NOT NULL REFERENCES intimacy_scenes (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            role_name TEXT NOT NULL DEFAULT '',
            consent_status TEXT NOT NULL DEFAULT 'pending'
                CHECK (consent_status IN ('pending', 'consented', 'declined',
                                          'withdrawn')),
            consent_on TEXT,
            consent_valid_days INTEGER NOT NULL DEFAULT 180
                CHECK (consent_valid_days BETWEEN 1 AND 730),
            boundaries TEXT NOT NULL DEFAULT '',
            understudy_person_id INTEGER REFERENCES people (id),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (scene_id, person_id),
            CHECK (understudy_person_id IS NULL
                   OR person_id <> understudy_person_id),
            CHECK (consent_status <> 'consented' OR consent_on IS NOT NULL)
        );
        CREATE INDEX idx_intimacy_participants_scene
            ON intimacy_participants (scene_id, consent_status);
        CREATE INDEX idx_intimacy_participants_person
            ON intimacy_participants (person_id, consent_status);
        CREATE INDEX idx_intimacy_participants_understudy
            ON intimacy_participants (understudy_person_id);

        CREATE TABLE intimacy_boundaries (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            person_id INTEGER NOT NULL REFERENCES people (id),
            production_id INTEGER NOT NULL REFERENCES productions (id),
            category TEXT NOT NULL
                CHECK (category IN ('kissing', 'touch_torso', 'touch_legs',
                                    'touch_face', 'nudity', 'simulated_sex',
                                    'language', 'other')),
            level TEXT NOT NULL
                CHECK (level IN ('allowed', 'ask_first', 'not_allowed')),
            declared_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_intimacy_boundaries_person_production
            ON intimacy_boundaries (person_id, production_id, category, declared_on);
        CREATE INDEX idx_intimacy_boundaries_production
            ON intimacy_boundaries (production_id, category);

        CREATE TABLE intimacy_steps (
            id INTEGER PRIMARY KEY,
            scene_id INTEGER NOT NULL REFERENCES intimacy_scenes (id),
            sequence INTEGER NOT NULL CHECK (sequence >= 1),
            description TEXT NOT NULL,
            contact_category TEXT NOT NULL
                CHECK (contact_category IN ('kissing', 'touch_torso', 'touch_legs',
                                            'touch_face', 'nudity', 'simulated_sex',
                                            'language', 'other')),
            duration_seconds INTEGER NOT NULL
                CHECK (duration_seconds BETWEEN 1 AND 3600),
            consent_checkpoint INTEGER NOT NULL DEFAULT 0
                CHECK (consent_checkpoint IN (0, 1)),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (scene_id, sequence)
        );
        CREATE INDEX idx_intimacy_steps_scene
            ON intimacy_steps (scene_id, sequence);

        CREATE TABLE intimacy_rehearsals (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            scene_id INTEGER NOT NULL REFERENCES intimacy_scenes (id),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            room TEXT NOT NULL,
            closed INTEGER NOT NULL DEFAULT 1 CHECK (closed IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'cancelled')),
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (ends_at > starts_at),
            CHECK (status <> 'cancelled' OR cancel_reason <> '')
        );
        CREATE INDEX idx_intimacy_rehearsals_scene
            ON intimacy_rehearsals (scene_id, status, starts_at);
        CREATE INDEX idx_intimacy_rehearsals_room
            ON intimacy_rehearsals (room, status, starts_at);
        CREATE INDEX idx_intimacy_rehearsals_starts
            ON intimacy_rehearsals (status, starts_at);

        CREATE TABLE intimacy_rehearsal_attendees (
            id INTEGER PRIMARY KEY,
            rehearsal_id INTEGER NOT NULL REFERENCES intimacy_rehearsals (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            essential INTEGER NOT NULL DEFAULT 1 CHECK (essential IN (0, 1)),
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (rehearsal_id, person_id)
        );
        CREATE INDEX idx_intimacy_rehearsal_attendees_rehearsal
            ON intimacy_rehearsal_attendees (rehearsal_id, essential);
        CREATE INDEX idx_intimacy_rehearsal_attendees_person
            ON intimacy_rehearsal_attendees (person_id);

        CREATE TABLE intimacy_riders (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            production_id INTEGER NOT NULL REFERENCES productions (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            version INTEGER NOT NULL CHECK (version >= 1),
            terms TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'signed', 'superseded')),
            signed_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (production_id, person_id, version),
            CHECK (status <> 'signed' OR signed_on IS NOT NULL)
        );
        CREATE INDEX idx_intimacy_riders_production_person
            ON intimacy_riders (production_id, person_id, status, version);
        CREATE INDEX idx_intimacy_riders_person
            ON intimacy_riders (person_id, status);

        CREATE TABLE intimacy_garments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('modesty_garment', 'barrier', 'robe', 'other')),
            size TEXT NOT NULL DEFAULT '',
            quantity INTEGER NOT NULL CHECK (quantity >= 0),
            unit_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (unit_cost_cents >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_intimacy_garments_kind
            ON intimacy_garments (kind, status);

        CREATE TABLE intimacy_garment_loans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            garment_id INTEGER NOT NULL REFERENCES intimacy_garments (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            scene_id INTEGER REFERENCES intimacy_scenes (id),
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            loaned_at TEXT NOT NULL,
            returned_at TEXT,
            laundry_status TEXT NOT NULL DEFAULT 'out'
                CHECK (laundry_status IN ('out', 'in_laundry', 'clean', 'lost')),
            notes TEXT NOT NULL DEFAULT '',
            CHECK (returned_at IS NULL OR returned_at >= loaned_at)
        );
        CREATE INDEX idx_intimacy_garment_loans_garment
            ON intimacy_garment_loans (garment_id, laundry_status);
        CREATE INDEX idx_intimacy_garment_loans_person
            ON intimacy_garment_loans (person_id, laundry_status);
        CREATE INDEX idx_intimacy_garment_loans_scene
            ON intimacy_garment_loans (scene_id, laundry_status);
        CREATE INDEX idx_intimacy_garment_loans_loaned
            ON intimacy_garment_loans (laundry_status, loaned_at);

        CREATE TABLE intimacy_checkins (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            scene_id INTEGER NOT NULL REFERENCES intimacy_scenes (id),
            person_id INTEGER NOT NULL REFERENCES people (id),
            performance_id INTEGER REFERENCES performances (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('pre_show', 'post_show', 'rehearsal')),
            status TEXT NOT NULL
                CHECK (status IN ('ok', 'concern', 'withdrawn')),
            checked_at TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_intimacy_checkins_scene_person
            ON intimacy_checkins (scene_id, person_id, checked_at);
        CREATE INDEX idx_intimacy_checkins_performance
            ON intimacy_checkins (performance_id, kind);
        CREATE INDEX idx_intimacy_checkins_status
            ON intimacy_checkins (status, checked_at);

        CREATE TABLE intimacy_incidents (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            scene_id INTEGER NOT NULL REFERENCES intimacy_scenes (id),
            reported_by_person_id INTEGER REFERENCES people (id),
            reported_by TEXT NOT NULL,
            severity TEXT NOT NULL
                CHECK (severity IN ('low', 'medium', 'high', 'critical')),
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'under_review', 'resolved')),
            resolution TEXT NOT NULL DEFAULT '',
            resolved_by TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            CHECK (status <> 'resolved'
                   OR (resolution <> '' AND resolved_by <> ''))
        );
        CREATE INDEX idx_intimacy_incidents_scene
            ON intimacy_incidents (scene_id, status, severity);
        CREATE INDEX idx_intimacy_incidents_status
            ON intimacy_incidents (status, severity);
        """,
    ),
    (
        85,
        """
        CREATE TABLE puppets (
                    id INTEGER PRIMARY KEY,
                    code TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL
                        CHECK (kind IN ('rod', 'hand', 'marionette', 'shadow',
                                        'bunraku', 'tabletop', 'giant', 'other')),
                    production_id INTEGER REFERENCES productions (id),
                    builder_person_id INTEGER REFERENCES people (id),
                    status TEXT NOT NULL DEFAULT 'in_build'
                        CHECK (status IN ('in_build', 'ready', 'in_repair', 'retired')),
                    operators_required INTEGER NOT NULL DEFAULT 1
                        CHECK (operators_required BETWEEN 1 AND 10),
                    weight_grams INTEGER NOT NULL DEFAULT 0 CHECK (weight_grams >= 0),
                    value_cents INTEGER NOT NULL DEFAULT 0 CHECK (value_cents >= 0),
                    inspection_interval_days INTEGER NOT NULL DEFAULT 90
                        CHECK (inspection_interval_days BETWEEN 1 AND 730),
                    last_inspected_on TEXT,
                    notes TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX idx_puppets_production_status
                    ON puppets (production_id, status);

                CREATE TABLE puppet_operators (
                    id INTEGER PRIMARY KEY,
                    puppet_id INTEGER NOT NULL REFERENCES puppets (id),
                    person_id INTEGER NOT NULL REFERENCES people (id),
                    role TEXT NOT NULL DEFAULT 'lead'
                        CHECK (role IN ('lead', 'assistant', 'voice')),
                    trained_on TEXT,
                    certified INTEGER NOT NULL DEFAULT 0 CHECK (certified IN (0, 1)),
                    notes TEXT NOT NULL DEFAULT '',
                    UNIQUE (puppet_id, person_id, role)
                );
                CREATE INDEX idx_puppet_operators_puppet
                    ON puppet_operators (puppet_id, role, certified);
                CREATE INDEX idx_puppet_operators_person
                    ON puppet_operators (person_id, role, certified);

                CREATE TABLE puppet_controls (
                    id INTEGER PRIMARY KEY,
                    puppet_id INTEGER NOT NULL REFERENCES puppets (id),
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL
                        CHECK (kind IN ('string', 'rod', 'trigger', 'cable',
                                        'mouth', 'eye', 'other')),
                    status TEXT NOT NULL DEFAULT 'ok'
                        CHECK (status IN ('ok', 'worn', 'broken', 'replaced')),
                    notes TEXT NOT NULL DEFAULT '',
                    UNIQUE (puppet_id, name)
                );
                CREATE INDEX idx_puppet_controls_puppet
                    ON puppet_controls (puppet_id, status);

                CREATE TABLE puppet_assignments (
                    id INTEGER PRIMARY KEY,
                    code TEXT NOT NULL UNIQUE,
                    puppet_id INTEGER NOT NULL REFERENCES puppets (id),
                    performance_id INTEGER NOT NULL REFERENCES performances (id),
                    lead_operator_person_id INTEGER REFERENCES people (id),
                    status TEXT NOT NULL DEFAULT 'planned'
                        CHECK (status IN ('planned', 'confirmed', 'cancelled',
                                          'performed')),
                    notes TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX idx_puppet_assignments_puppet_status
                    ON puppet_assignments (puppet_id, status);
                CREATE INDEX idx_puppet_assignments_performance
                    ON puppet_assignments (performance_id, status);
                CREATE INDEX idx_puppet_assignments_lead
                    ON puppet_assignments (lead_operator_person_id, status);

                CREATE TABLE puppet_maintenance (
                    id INTEGER PRIMARY KEY,
                    code TEXT NOT NULL UNIQUE,
                    puppet_id INTEGER NOT NULL REFERENCES puppets (id),
                    kind TEXT NOT NULL
                        CHECK (kind IN ('repair', 'cleaning', 'stringing', 'repaint',
                                        'inspection', 'mechanism')),
                    status TEXT NOT NULL DEFAULT 'scheduled'
                        CHECK (status IN ('scheduled', 'in_progress', 'done',
                                          'cancelled')),
                    technician_person_id INTEGER REFERENCES people (id),
                    scheduled_on TEXT NOT NULL,
                    started_on TEXT,
                    completed_on TEXT,
                    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
                    notes TEXT NOT NULL DEFAULT '',
                    CHECK (completed_on IS NULL OR started_on IS NOT NULL),
                    CHECK (status <> 'done' OR completed_on IS NOT NULL)
                );
                CREATE INDEX idx_puppet_maintenance_puppet
                    ON puppet_maintenance (puppet_id, status, scheduled_on);

                CREATE TABLE puppet_rehearsals (
                    id INTEGER PRIMARY KEY,
                    code TEXT NOT NULL UNIQUE,
                    puppet_id INTEGER NOT NULL REFERENCES puppets (id),
                    starts_at TEXT NOT NULL,
                    ends_at TEXT NOT NULL,
                    room TEXT NOT NULL,
                    focus TEXT NOT NULL DEFAULT 'manipulation'
                        CHECK (focus IN ('manipulation', 'voice', 'sync', 'fight',
                                         'dance', 'other')),
                    status TEXT NOT NULL DEFAULT 'scheduled'
                        CHECK (status IN ('scheduled', 'completed', 'cancelled')),
                    cancel_reason TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    CHECK (ends_at > starts_at),
                    CHECK (status <> 'cancelled' OR cancel_reason <> '')
                );
                CREATE INDEX idx_puppet_rehearsals_puppet
                    ON puppet_rehearsals (puppet_id, starts_at);
                CREATE INDEX idx_puppet_rehearsals_room
                    ON puppet_rehearsals (room, status, starts_at);

                CREATE TABLE puppet_rehearsal_attendees (
                    id INTEGER PRIMARY KEY,
                    rehearsal_id INTEGER NOT NULL REFERENCES puppet_rehearsals (id),
                    person_id INTEGER NOT NULL REFERENCES people (id),
                    notes TEXT NOT NULL DEFAULT '',
                    UNIQUE (rehearsal_id, person_id)
                );
                CREATE INDEX idx_puppet_rehearsal_attendees_rehearsal
                    ON puppet_rehearsal_attendees (rehearsal_id);
                CREATE INDEX idx_puppet_rehearsal_attendees_person
                    ON puppet_rehearsal_attendees (person_id);

                CREATE TABLE puppet_damage (
                    id INTEGER PRIMARY KEY,
                    code TEXT NOT NULL UNIQUE,
                    puppet_id INTEGER NOT NULL REFERENCES puppets (id),
                    performance_id INTEGER REFERENCES performances (id),
                    reported_by TEXT NOT NULL,
                    severity TEXT NOT NULL
                        CHECK (severity IN ('minor', 'major', 'critical')),
                    description TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open'
                        CHECK (status IN ('open', 'in_repair', 'repaired',
                                          'written_off')),
                    repair_cost_cents INTEGER NOT NULL DEFAULT 0
                        CHECK (repair_cost_cents >= 0),
                    resolved_on TEXT,
                    notes TEXT NOT NULL DEFAULT '',
                    CHECK (status NOT IN ('repaired', 'written_off')
                           OR resolved_on IS NOT NULL)
                );
                CREATE INDEX idx_puppet_damage_puppet_status
                    ON puppet_damage (puppet_id, status, severity);

                CREATE TABLE puppet_transport (
                    id INTEGER PRIMARY KEY,
                    code TEXT NOT NULL UNIQUE,
                    puppet_id INTEGER NOT NULL REFERENCES puppets (id),
                    from_location TEXT NOT NULL,
                    to_location TEXT NOT NULL,
                    crate_code TEXT NOT NULL DEFAULT '',
                    departs_at TEXT NOT NULL,
                    arrives_at TEXT NOT NULL,
                    condition_out TEXT NOT NULL DEFAULT 'good'
                        CHECK (condition_out IN ('good', 'worn', 'damaged')),
                    condition_in TEXT
                        CHECK (condition_in IS NULL
                               OR condition_in IN ('good', 'worn', 'damaged')),
                    status TEXT NOT NULL DEFAULT 'planned'
                        CHECK (status IN ('planned', 'in_transit', 'arrived',
                                          'cancelled')),
                    notes TEXT NOT NULL DEFAULT '',
                    CHECK (arrives_at >= departs_at)
                );
                CREATE INDEX idx_puppet_transport_puppet
                    ON puppet_transport (puppet_id, status, departs_at);
        """,
    ),
    (
        86,
        """
        CREATE TABLE laser_units (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            name TEXT NOT NULL,
                            laser_class TEXT NOT NULL
                                CHECK (laser_class IN ('3R', '3B', '4')),
                            wavelength_nm INTEGER NOT NULL
                                CHECK (wavelength_nm BETWEEN 380 AND 1400),
                            max_power_mw INTEGER NOT NULL
                                CHECK (max_power_mw BETWEEN 1 AND 100000),
                            scan_capable INTEGER NOT NULL DEFAULT 1
                                CHECK (scan_capable IN (0, 1)),
                            status TEXT NOT NULL DEFAULT 'active'
                                CHECK (status IN ('active', 'maintenance', 'retired')),
                            purchase_cost_cents INTEGER NOT NULL DEFAULT 0
                                CHECK (purchase_cost_cents >= 0),
                            notes TEXT NOT NULL DEFAULT ''
                        );
                        CREATE INDEX idx_laser_units_status
                            ON laser_units (status, laser_class);

                        CREATE TABLE laser_operators (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            person_id INTEGER NOT NULL REFERENCES people (id),
                            role TEXT NOT NULL DEFAULT 'operator'
                                CHECK (role IN ('lso', 'operator')),
                            certified_on TEXT NOT NULL,
                            expires_on TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'active'
                                CHECK (status IN ('active', 'suspended', 'expired')),
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (expires_on > certified_on),
                            UNIQUE (person_id, role)
                        );
                        CREATE INDEX idx_laser_operators_person
                            ON laser_operators (person_id, role, status);
                        CREATE INDEX idx_laser_operators_expiry
                            ON laser_operators (status, expires_on);

                        CREATE TABLE laser_shows (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            production_id INTEGER NOT NULL REFERENCES productions (id),
                            title TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'draft'
                                CHECK (status IN ('draft', 'risk_assessed',
                                                  'approved', 'retired')),
                            lso_person_id INTEGER REFERENCES people (id),
                            audience_scanning INTEGER NOT NULL DEFAULT 0
                                CHECK (audience_scanning IN (0, 1)),
                            approved_by TEXT NOT NULL DEFAULT '',
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (status <> 'approved' OR approved_by <> '')
                        );
                        CREATE INDEX idx_laser_shows_production_status
                            ON laser_shows (production_id, status);
                        CREATE INDEX idx_laser_shows_lso
                            ON laser_shows (lso_person_id, status);

                        CREATE TABLE laser_cues (
                            id INTEGER PRIMARY KEY,
                            show_id INTEGER NOT NULL REFERENCES laser_shows (id),
                            unit_id INTEGER NOT NULL REFERENCES laser_units (id),
                            sequence INTEGER NOT NULL CHECK (sequence >= 1),
                            description TEXT NOT NULL,
                            effect TEXT NOT NULL
                                CHECK (effect IN ('beam', 'fan', 'tunnel',
                                                  'liquid_sky', 'cone', 'other')),
                            power_mw INTEGER NOT NULL CHECK (power_mw >= 1),
                            scan_angle_deg INTEGER NOT NULL DEFAULT 30
                                CHECK (scan_angle_deg BETWEEN 1 AND 180),
                            dwell_ms INTEGER NOT NULL DEFAULT 0 CHECK (dwell_ms >= 0),
                            target_zone TEXT NOT NULL DEFAULT 'stage'
                                CHECK (target_zone IN ('stage', 'above_audience',
                                                       'audience', 'other')),
                            notes TEXT NOT NULL DEFAULT '',
                            UNIQUE (show_id, sequence)
                        );
                        CREATE INDEX idx_laser_cues_show
                            ON laser_cues (show_id, sequence);
                        CREATE INDEX idx_laser_cues_unit
                            ON laser_cues (unit_id, show_id);

                        CREATE TABLE laser_zones (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            show_id INTEGER NOT NULL REFERENCES laser_shows (id),
                            name TEXT NOT NULL,
                            kind TEXT NOT NULL
                                CHECK (kind IN ('audience', 'stage', 'performer',
                                                'exclusion')),
                            min_distance_m_x10 INTEGER NOT NULL DEFAULT 0
                                CHECK (min_distance_m_x10 >= 0),
                            notes TEXT NOT NULL DEFAULT ''
                        );
                        CREATE INDEX idx_laser_zones_show
                            ON laser_zones (show_id, kind, min_distance_m_x10);

                        CREATE TABLE laser_measurements (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            show_id INTEGER NOT NULL REFERENCES laser_shows (id),
                            cue_id INTEGER REFERENCES laser_cues (id),
                            zone_id INTEGER REFERENCES laser_zones (id),
                            measured_on TEXT NOT NULL,
                            measured_by TEXT NOT NULL,
                            irradiance_uw_cm2 INTEGER NOT NULL
                                CHECK (irradiance_uw_cm2 >= 0),
                            limit_uw_cm2 INTEGER NOT NULL CHECK (limit_uw_cm2 >= 1),
                            instrument TEXT NOT NULL DEFAULT '',
                            notes TEXT NOT NULL DEFAULT ''
                        );
                        CREATE INDEX idx_laser_measurements_show
                            ON laser_measurements (show_id, measured_on, id);
                        CREATE INDEX idx_laser_measurements_cue
                            ON laser_measurements (cue_id, measured_on, id);
                        CREATE INDEX idx_laser_measurements_zone
                            ON laser_measurements (zone_id, measured_on, id);

                        CREATE TABLE laser_checks (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            show_id INTEGER NOT NULL REFERENCES laser_shows (id),
                            performance_id INTEGER REFERENCES performances (id),
                            kind TEXT NOT NULL
                                CHECK (kind IN ('pre_show', 'alignment',
                                                'scan_fail_test', 'interlock_test',
                                                'e_stop_test')),
                            result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
                            checked_at TEXT NOT NULL,
                            checked_by TEXT NOT NULL,
                            notes TEXT NOT NULL DEFAULT ''
                        );
                        CREATE INDEX idx_laser_checks_show
                            ON laser_checks (show_id, kind, checked_at, id);
                        CREATE INDEX idx_laser_checks_performance
                            ON laser_checks (performance_id, kind, checked_at, id);

                        CREATE TABLE laser_incidents (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            show_id INTEGER REFERENCES laser_shows (id),
                            unit_id INTEGER REFERENCES laser_units (id),
                            reported_by TEXT NOT NULL,
                            severity TEXT NOT NULL
                                CHECK (severity IN ('low', 'medium', 'high',
                                                    'critical')),
                            description TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'open'
                                CHECK (status IN ('open', 'under_review', 'resolved')),
                            resolution TEXT NOT NULL DEFAULT '',
                            resolved_by TEXT NOT NULL DEFAULT '',
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (status <> 'resolved'
                                   OR (resolution <> '' AND resolved_by <> ''))
                        );
                        CREATE INDEX idx_laser_incidents_show
                            ON laser_incidents (show_id, status, severity);
                        CREATE INDEX idx_laser_incidents_unit
                            ON laser_incidents (unit_id, status, severity);
                        CREATE INDEX idx_laser_incidents_status
                            ON laser_incidents (status, severity);

                        CREATE TABLE laser_maintenance (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            unit_id INTEGER NOT NULL REFERENCES laser_units (id),
                            kind TEXT NOT NULL
                                CHECK (kind IN ('alignment', 'optics_clean',
                                                'scan_fail_calibration', 'repair',
                                                'inspection')),
                            status TEXT NOT NULL DEFAULT 'scheduled'
                                CHECK (status IN ('scheduled', 'in_progress', 'done',
                                                  'cancelled')),
                            scheduled_on TEXT NOT NULL,
                            completed_on TEXT,
                            cost_cents INTEGER NOT NULL DEFAULT 0
                                CHECK (cost_cents >= 0),
                            technician TEXT NOT NULL DEFAULT '',
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (status <> 'done' OR completed_on IS NOT NULL)
                        );
                        CREATE INDEX idx_laser_maintenance_unit
                            ON laser_maintenance (unit_id, status, scheduled_on);
                        CREATE INDEX idx_laser_maintenance_kind
                            ON laser_maintenance (kind, status, completed_on);

                        CREATE TABLE laser_hires (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            unit_id INTEGER NOT NULL REFERENCES laser_units (id),
                            hirer TEXT NOT NULL,
                            starts_on TEXT NOT NULL,
                            ends_on TEXT NOT NULL,
                            fee_cents INTEGER NOT NULL DEFAULT 0
                                CHECK (fee_cents >= 0),
                            deposit_cents INTEGER NOT NULL DEFAULT 0
                                CHECK (deposit_cents >= 0),
                            status TEXT NOT NULL DEFAULT 'booked'
                                CHECK (status IN ('booked', 'out', 'returned',
                                                  'cancelled')),
                            condition_out TEXT NOT NULL DEFAULT 'good'
                                CHECK (condition_out IN ('good', 'worn', 'damaged')),
                            condition_in TEXT
                                CHECK (condition_in IS NULL
                                       OR condition_in IN ('good', 'worn', 'damaged')),
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (ends_on >= starts_on)
                        );
                        CREATE INDEX idx_laser_hires_unit
                            ON laser_hires (unit_id, status, starts_on, ends_on);
                        CREATE INDEX idx_laser_hires_status
                            ON laser_hires (status, ends_on);
        """,
    ),
    (
        87,
        """
        CREATE TABLE drone_units (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            name TEXT NOT NULL,
                            serial TEXT NOT NULL UNIQUE,
                            aircraft_class TEXT NOT NULL
                                CHECK (aircraft_class IN ('micro', 'light',
                                                          'medium', 'heavy')),
                            max_takeoff_weight_g INTEGER NOT NULL
                                CHECK (max_takeoff_weight_g BETWEEN 1 AND 150000),
                            max_speed_kmh INTEGER NOT NULL
                                CHECK (max_speed_kmh BETWEEN 1 AND 200),
                            max_altitude_m INTEGER NOT NULL
                                CHECK (max_altitude_m BETWEEN 1 AND 500),
                            status TEXT NOT NULL DEFAULT 'active'
                                CHECK (status IN ('active', 'maintenance',
                                                  'retired')),
                            flight_minutes INTEGER NOT NULL DEFAULT 0
                                CHECK (flight_minutes >= 0),
                            purchase_cost_cents INTEGER NOT NULL DEFAULT 0
                                CHECK (purchase_cost_cents >= 0),
                            notes TEXT NOT NULL DEFAULT ''
                        );
                        CREATE INDEX idx_drone_units_status
                            ON drone_units (status, aircraft_class);

                        CREATE TABLE drone_pilots (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            person_id INTEGER NOT NULL UNIQUE
                                REFERENCES people (id),
                            licence_class TEXT NOT NULL
                                CHECK (licence_class IN ('micro', 'light',
                                                         'medium', 'heavy')),
                            licence_number TEXT NOT NULL DEFAULT '',
                            certified_on TEXT NOT NULL,
                            expires_on TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'active'
                                CHECK (status IN ('active', 'suspended',
                                                  'expired')),
                            flight_minutes INTEGER NOT NULL DEFAULT 0
                                CHECK (flight_minutes >= 0),
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (expires_on > certified_on)
                        );
                        CREATE INDEX idx_drone_pilots_person
                            ON drone_pilots (person_id, status);
                        CREATE INDEX idx_drone_pilots_expiry
                            ON drone_pilots (status, expires_on);

                        CREATE TABLE drone_shows (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            production_id INTEGER NOT NULL
                                REFERENCES productions (id),
                            title TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'draft'
                                CHECK (status IN ('draft', 'risk_assessed',
                                                  'approved', 'flown',
                                                  'retired')),
                            pic_person_id INTEGER REFERENCES people (id),
                            approved_by TEXT NOT NULL DEFAULT '',
                            flown_on TEXT,
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (status <> 'approved' OR approved_by <> ''),
                            CHECK (status <> 'flown' OR flown_on IS NOT NULL)
                        );
                        CREATE INDEX idx_drone_shows_production_status
                            ON drone_shows (production_id, status);
                        CREATE INDEX idx_drone_shows_pic
                            ON drone_shows (pic_person_id, status);

                        CREATE TABLE drone_zones (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            show_id INTEGER NOT NULL
                                REFERENCES drone_shows (id),
                            name TEXT NOT NULL,
                            kind TEXT NOT NULL
                                CHECK (kind IN ('audience', 'performer',
                                                'stage', 'exclusion')),
                            max_altitude_m INTEGER NOT NULL DEFAULT 0
                                CHECK (max_altitude_m BETWEEN 0 AND 500),
                            min_audience_distance_m INTEGER NOT NULL DEFAULT 0
                                CHECK (min_audience_distance_m
                                       BETWEEN 0 AND 10000),
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (kind <> 'exclusion'
                                   OR max_altitude_m = 0)
                        );
                        CREATE INDEX idx_drone_zones_show
                            ON drone_zones (show_id, kind, max_altitude_m);

                        CREATE TABLE drone_batteries (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            serial TEXT NOT NULL UNIQUE,
                            cycles INTEGER NOT NULL DEFAULT 0
                                CHECK (cycles BETWEEN 0 AND 100000),
                            health_pct INTEGER NOT NULL DEFAULT 100
                                CHECK (health_pct BETWEEN 0 AND 100),
                            charge_pct INTEGER NOT NULL DEFAULT 100
                                CHECK (charge_pct BETWEEN 0 AND 100),
                            status TEXT NOT NULL DEFAULT 'available'
                                CHECK (status IN ('available', 'charging',
                                                  'quarantined', 'retired')),
                            purchase_cost_cents INTEGER NOT NULL DEFAULT 0
                                CHECK (purchase_cost_cents >= 0),
                            notes TEXT NOT NULL DEFAULT ''
                        );
                        CREATE INDEX idx_drone_batteries_status
                            ON drone_batteries (status, health_pct, charge_pct);

                        CREATE TABLE drone_sorties (
                            id INTEGER PRIMARY KEY,
                            show_id INTEGER NOT NULL
                                REFERENCES drone_shows (id),
                            unit_id INTEGER NOT NULL
                                REFERENCES drone_units (id),
                            battery_id INTEGER NOT NULL
                                REFERENCES drone_batteries (id),
                            zone_id INTEGER NOT NULL
                                REFERENCES drone_zones (id),
                            sequence INTEGER NOT NULL CHECK (sequence >= 1),
                            description TEXT NOT NULL,
                            effect TEXT NOT NULL
                                CHECK (effect IN ('formation', 'light_painting',
                                                  'reveal', 'chase', 'finale',
                                                  'other')),
                            altitude_m INTEGER NOT NULL
                                CHECK (altitude_m BETWEEN 1 AND 500),
                            speed_kmh INTEGER NOT NULL
                                CHECK (speed_kmh BETWEEN 1 AND 200),
                            duration_minutes INTEGER NOT NULL
                                CHECK (duration_minutes BETWEEN 1 AND 120),
                            audience_distance_m INTEGER NOT NULL
                                CHECK (audience_distance_m
                                       BETWEEN 0 AND 10000),
                            status TEXT NOT NULL DEFAULT 'planned'
                                CHECK (status IN ('planned', 'flown',
                                                  'cancelled')),
                            flown_minutes INTEGER
                                CHECK (flown_minutes IS NULL
                                       OR flown_minutes >= 1),
                            battery_drain_pct INTEGER
                                CHECK (battery_drain_pct IS NULL
                                       OR battery_drain_pct
                                          BETWEEN 0 AND 100),
                            flown_on TEXT,
                            notes TEXT NOT NULL DEFAULT '',
                            UNIQUE (show_id, sequence),
                            CHECK (status <> 'flown'
                                   OR (flown_minutes IS NOT NULL
                                       AND battery_drain_pct IS NOT NULL
                                       AND flown_on IS NOT NULL))
                        );
                        CREATE INDEX idx_drone_sorties_show
                            ON drone_sorties (show_id, sequence);
                        CREATE INDEX idx_drone_sorties_unit
                            ON drone_sorties (unit_id, show_id, status);
                        CREATE INDEX idx_drone_sorties_battery
                            ON drone_sorties (battery_id, show_id, status);

                        CREATE TABLE drone_weather (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            show_id INTEGER NOT NULL
                                REFERENCES drone_shows (id),
                            performance_id INTEGER
                                REFERENCES performances (id),
                            recorded_at TEXT NOT NULL,
                            recorded_by TEXT NOT NULL,
                            wind_kmh INTEGER NOT NULL
                                CHECK (wind_kmh BETWEEN 0 AND 300),
                            gust_kmh INTEGER NOT NULL
                                CHECK (gust_kmh BETWEEN 0 AND 300),
                            visibility_m INTEGER NOT NULL
                                CHECK (visibility_m BETWEEN 0 AND 100000),
                            temperature_c INTEGER
                                CHECK (temperature_c IS NULL
                                       OR temperature_c BETWEEN -60 AND 60),
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (gust_kmh >= wind_kmh)
                        );
                        CREATE INDEX idx_drone_weather_show
                            ON drone_weather (show_id, recorded_at, id);
                        CREATE INDEX idx_drone_weather_performance
                            ON drone_weather (performance_id, recorded_at, id);

                        CREATE TABLE drone_checks (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            show_id INTEGER NOT NULL
                                REFERENCES drone_shows (id),
                            performance_id INTEGER
                                REFERENCES performances (id),
                            kind TEXT NOT NULL
                                CHECK (kind IN ('airframe', 'battery', 'gps',
                                                'geofence', 'comms',
                                                'failsafe')),
                            result TEXT NOT NULL
                                CHECK (result IN ('pass', 'fail')),
                            checked_at TEXT NOT NULL,
                            checked_by TEXT NOT NULL,
                            notes TEXT NOT NULL DEFAULT ''
                        );
                        CREATE INDEX idx_drone_checks_show
                            ON drone_checks (show_id, kind, checked_at, id);
                        CREATE INDEX idx_drone_checks_performance
                            ON drone_checks (performance_id, kind,
                                             checked_at, id);

                        CREATE TABLE drone_incidents (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            show_id INTEGER REFERENCES drone_shows (id),
                            unit_id INTEGER REFERENCES drone_units (id),
                            reported_by TEXT NOT NULL,
                            severity TEXT NOT NULL
                                CHECK (severity IN ('low', 'medium', 'high',
                                                    'critical')),
                            description TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'open'
                                CHECK (status IN ('open', 'under_review',
                                                  'resolved')),
                            resolution TEXT NOT NULL DEFAULT '',
                            resolved_by TEXT NOT NULL DEFAULT '',
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (status <> 'resolved'
                                   OR (resolution <> ''
                                       AND resolved_by <> ''))
                        );
                        CREATE INDEX idx_drone_incidents_show
                            ON drone_incidents (show_id, status, severity);
                        CREATE INDEX idx_drone_incidents_unit
                            ON drone_incidents (unit_id, status, severity);
                        CREATE INDEX idx_drone_incidents_status
                            ON drone_incidents (status, severity);

                        CREATE TABLE drone_maintenance (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            unit_id INTEGER NOT NULL
                                REFERENCES drone_units (id),
                            kind TEXT NOT NULL
                                CHECK (kind IN ('inspection', 'calibration',
                                                'repair', 'motor_service',
                                                'firmware')),
                            status TEXT NOT NULL DEFAULT 'scheduled'
                                CHECK (status IN ('scheduled', 'in_progress',
                                                  'done', 'cancelled')),
                            scheduled_on TEXT NOT NULL,
                            completed_on TEXT,
                            cost_cents INTEGER NOT NULL DEFAULT 0
                                CHECK (cost_cents >= 0),
                            technician TEXT NOT NULL DEFAULT '',
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (status <> 'done'
                                   OR completed_on IS NOT NULL)
                        );
                        CREATE INDEX idx_drone_maintenance_unit
                            ON drone_maintenance (unit_id, status,
                                                  scheduled_on);
                        CREATE INDEX idx_drone_maintenance_kind
                            ON drone_maintenance (kind, status, completed_on);

                        CREATE TABLE drone_hires (
                            id INTEGER PRIMARY KEY,
                            code TEXT NOT NULL UNIQUE,
                            unit_id INTEGER NOT NULL
                                REFERENCES drone_units (id),
                            hirer TEXT NOT NULL,
                            starts_on TEXT NOT NULL,
                            ends_on TEXT NOT NULL,
                            fee_cents INTEGER NOT NULL DEFAULT 0
                                CHECK (fee_cents >= 0),
                            deposit_cents INTEGER NOT NULL DEFAULT 0
                                CHECK (deposit_cents >= 0),
                            status TEXT NOT NULL DEFAULT 'booked'
                                CHECK (status IN ('booked', 'out', 'returned',
                                                  'cancelled')),
                            condition_out TEXT NOT NULL DEFAULT 'good'
                                CHECK (condition_out IN ('good', 'worn',
                                                         'damaged')),
                            condition_in TEXT
                                CHECK (condition_in IS NULL
                                       OR condition_in IN ('good', 'worn',
                                                           'damaged')),
                            returned_on TEXT,
                            notes TEXT NOT NULL DEFAULT '',
                            CHECK (ends_on >= starts_on),
                            CHECK (status <> 'returned'
                                   OR returned_on IS NOT NULL)
                        );
                        CREATE INDEX idx_drone_hires_unit
                            ON drone_hires (unit_id, status, starts_on,
                                            ends_on);
                        CREATE INDEX idx_drone_hires_status
                            ON drone_hires (status, ends_on);
        """,
    ),
    (
        88,
        """
CREATE TABLE power_generators (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kva_x10 INTEGER NOT NULL CHECK (kva_x10 BETWEEN 10 AND 100000),
    fuel_type TEXT NOT NULL DEFAULT 'diesel'
        CHECK (fuel_type IN ('diesel', 'petrol', 'hvo', 'gas')),
    reserve_percent INTEGER NOT NULL DEFAULT 20
        CHECK (reserve_percent BETWEEN 0 AND 90),
    tank_litres_x10 INTEGER NOT NULL DEFAULT 0
        CHECK (tank_litres_x10 >= 0),
    fuel_litres_x10 INTEGER NOT NULL DEFAULT 0
        CHECK (fuel_litres_x10 >= 0),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'maintenance', 'retired')),
    purchase_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (purchase_cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    CHECK (fuel_litres_x10 <= tank_litres_x10 OR tank_litres_x10 = 0)
);
CREATE INDEX idx_power_generators_status
    ON power_generators (status, fuel_type);

CREATE TABLE power_boards (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    generator_id INTEGER REFERENCES power_generators (id),
    rating_amps INTEGER NOT NULL CHECK (rating_amps BETWEEN 1 AND 5000),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'maintenance', 'retired')),
    purchase_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (purchase_cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_power_boards_generator
    ON power_boards (generator_id, status);
CREATE INDEX idx_power_boards_status ON power_boards (status);

CREATE TABLE power_cables (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    length_m_x10 INTEGER NOT NULL CHECK (length_m_x10 BETWEEN 1 AND 100000),
    cross_section_mm2_x10 INTEGER NOT NULL
        CHECK (cross_section_mm2_x10 IN
            (15, 25, 40, 60, 100, 160, 250, 350, 500, 700, 950, 1200)),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'maintenance', 'retired')),
    purchase_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (purchase_cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_power_cables_status
    ON power_cables (status, cross_section_mm2_x10);

CREATE TABLE power_circuits (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    board_id INTEGER NOT NULL REFERENCES power_boards (id),
    cable_id INTEGER REFERENCES power_cables (id),
    name TEXT NOT NULL,
    phase TEXT NOT NULL DEFAULT 'L1'
        CHECK (phase IN ('L1', 'L2', 'L3', 'three_phase')),
    breaker_amps INTEGER NOT NULL CHECK (breaker_amps BETWEEN 1 AND 5000),
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_power_circuits_board
    ON power_circuits (board_id, phase, code);
CREATE INDEX idx_power_circuits_cable ON power_circuits (cable_id);

CREATE TABLE power_plans (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    production_id INTEGER NOT NULL REFERENCES productions (id),
    title TEXT NOT NULL,
    planner TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'assessed', 'approved', 'retired')),
    approved_by TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    CHECK (status <> 'approved' OR approved_by <> '')
);
CREATE INDEX idx_power_plans_production_status
    ON power_plans (production_id, status);

CREATE TABLE power_loads (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER NOT NULL REFERENCES power_plans (id),
    circuit_id INTEGER NOT NULL REFERENCES power_circuits (id),
    performance_id INTEGER REFERENCES performances (id),
    description TEXT NOT NULL,
    watts INTEGER NOT NULL CHECK (watts BETWEEN 1 AND 10000000),
    pf_x100 INTEGER NOT NULL DEFAULT 100 CHECK (pf_x100 BETWEEN 10 AND 100),
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity BETWEEN 1 AND 10000),
    priority TEXT NOT NULL DEFAULT 'important'
        CHECK (priority IN ('critical', 'important', 'shed_first')),
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_power_loads_plan ON power_loads (plan_id, priority, code);
CREATE INDEX idx_power_loads_circuit ON power_loads (circuit_id, plan_id);
CREATE INDEX idx_power_loads_performance
    ON power_loads (performance_id, plan_id);

CREATE TABLE power_inspections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    generator_id INTEGER REFERENCES power_generators (id),
    board_id INTEGER REFERENCES power_boards (id),
    cable_id INTEGER REFERENCES power_cables (id),
    kind TEXT NOT NULL DEFAULT 'pat'
        CHECK (kind IN ('pat', 'visual', 'thermal', 'load_bank')),
    tested_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    tester TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    CHECK (expires_on > tested_on),
    CHECK ((generator_id IS NOT NULL) + (board_id IS NOT NULL)
           + (cable_id IS NOT NULL) = 1)
);
CREATE INDEX idx_power_inspections_generator
    ON power_inspections (generator_id, tested_on, id);
CREATE INDEX idx_power_inspections_board
    ON power_inspections (board_id, tested_on, id);
CREATE INDEX idx_power_inspections_cable
    ON power_inspections (cable_id, tested_on, id);
CREATE INDEX idx_power_inspections_expiry
    ON power_inspections (result, expires_on);

CREATE TABLE power_tests (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    board_id INTEGER NOT NULL REFERENCES power_boards (id),
    kind TEXT NOT NULL CHECK (kind IN ('rcd', 'earth')),
    tested_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    rcd_trip_ms INTEGER CHECK (rcd_trip_ms IS NULL
                               OR rcd_trip_ms BETWEEN 0 AND 100000),
    rcd_trip_ma INTEGER CHECK (rcd_trip_ma IS NULL
                               OR rcd_trip_ma BETWEEN 0 AND 100000),
    earth_ohms_x100 INTEGER CHECK (earth_ohms_x100 IS NULL
                                   OR earth_ohms_x100 >= 0),
    tester TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    CHECK (expires_on > tested_on),
    CHECK ((kind = 'rcd' AND rcd_trip_ms IS NOT NULL
            AND rcd_trip_ma IS NOT NULL AND earth_ohms_x100 IS NULL)
           OR (kind = 'earth' AND earth_ohms_x100 IS NOT NULL
               AND rcd_trip_ms IS NULL AND rcd_trip_ma IS NULL))
);
CREATE INDEX idx_power_tests_board
    ON power_tests (board_id, kind, tested_on, id);
CREATE INDEX idx_power_tests_expiry ON power_tests (kind, expires_on);

CREATE TABLE power_fuel (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    generator_id INTEGER NOT NULL REFERENCES power_generators (id),
    performance_id INTEGER REFERENCES performances (id),
    logged_on TEXT NOT NULL,
    litres_x10 INTEGER NOT NULL CHECK (litres_x10 BETWEEN 1 AND 10000000),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    hours_run_x10 INTEGER NOT NULL DEFAULT 0
        CHECK (hours_run_x10 BETWEEN 0 AND 1000000),
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_power_fuel_generator
    ON power_fuel (generator_id, logged_on, id);
CREATE INDEX idx_power_fuel_performance
    ON power_fuel (performance_id, generator_id);

CREATE TABLE power_checks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER NOT NULL REFERENCES power_plans (id),
    performance_id INTEGER REFERENCES performances (id),
    kind TEXT NOT NULL
        CHECK (kind IN ('pre_show', 'phase_balance', 'rcd_test',
                        'earth_test', 'fuel_check')),
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    checked_at TEXT NOT NULL,
    checked_by TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_power_checks_plan
    ON power_checks (plan_id, kind, checked_at, id);
CREATE INDEX idx_power_checks_performance
    ON power_checks (performance_id, kind, checked_at, id);

CREATE TABLE power_incidents (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER REFERENCES power_plans (id),
    generator_id INTEGER REFERENCES power_generators (id),
    board_id INTEGER REFERENCES power_boards (id),
    cable_id INTEGER REFERENCES power_cables (id),
    reported_by TEXT NOT NULL,
    severity TEXT NOT NULL
        CHECK (severity IN ('low', 'medium', 'high', 'critical')),
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'under_review', 'resolved')),
    resolution TEXT NOT NULL DEFAULT '',
    resolved_by TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    CHECK (plan_id IS NOT NULL OR generator_id IS NOT NULL
           OR board_id IS NOT NULL OR cable_id IS NOT NULL),
    CHECK (status <> 'resolved'
           OR (resolution <> '' AND resolved_by <> ''))
);
CREATE INDEX idx_power_incidents_plan
    ON power_incidents (plan_id, status, severity);
CREATE INDEX idx_power_incidents_generator
    ON power_incidents (generator_id, status, severity);
CREATE INDEX idx_power_incidents_board
    ON power_incidents (board_id, status, severity);
CREATE INDEX idx_power_incidents_cable
    ON power_incidents (cable_id, status, severity);
CREATE INDEX idx_power_incidents_status
    ON power_incidents (status, severity);

CREATE TABLE power_maintenance (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    generator_id INTEGER REFERENCES power_generators (id),
    board_id INTEGER REFERENCES power_boards (id),
    cable_id INTEGER REFERENCES power_cables (id),
    kind TEXT NOT NULL
        CHECK (kind IN ('service', 'repair', 'inspection', 'load_test')),
    status TEXT NOT NULL DEFAULT 'scheduled'
        CHECK (status IN ('scheduled', 'in_progress', 'done', 'cancelled')),
    scheduled_on TEXT NOT NULL,
    completed_on TEXT,
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    technician TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    CHECK ((generator_id IS NOT NULL) + (board_id IS NOT NULL)
           + (cable_id IS NOT NULL) = 1),
    CHECK (status <> 'done' OR completed_on IS NOT NULL)
);
CREATE INDEX idx_power_maintenance_generator
    ON power_maintenance (generator_id, status, scheduled_on);
CREATE INDEX idx_power_maintenance_board
    ON power_maintenance (board_id, status, scheduled_on);
CREATE INDEX idx_power_maintenance_cable
    ON power_maintenance (cable_id, status, scheduled_on);
CREATE INDEX idx_power_maintenance_kind
    ON power_maintenance (kind, status, completed_on);

CREATE TABLE power_hires (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    generator_id INTEGER REFERENCES power_generators (id),
    board_id INTEGER REFERENCES power_boards (id),
    cable_id INTEGER REFERENCES power_cables (id),
    hirer TEXT NOT NULL,
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
    deposit_cents INTEGER NOT NULL DEFAULT 0 CHECK (deposit_cents >= 0),
    status TEXT NOT NULL DEFAULT 'booked'
        CHECK (status IN ('booked', 'out', 'returned', 'cancelled')),
    condition_out TEXT NOT NULL DEFAULT 'good'
        CHECK (condition_out IN ('good', 'worn', 'damaged')),
    condition_in TEXT
        CHECK (condition_in IS NULL
               OR condition_in IN ('good', 'worn', 'damaged')),
    notes TEXT NOT NULL DEFAULT '',
    CHECK ((generator_id IS NOT NULL) + (board_id IS NOT NULL)
           + (cable_id IS NOT NULL) = 1),
    CHECK (ends_on >= starts_on)
);
CREATE INDEX idx_power_hires_generator
    ON power_hires (generator_id, status, starts_on, ends_on);
CREATE INDEX idx_power_hires_board
    ON power_hires (board_id, status, starts_on, ends_on);
CREATE INDEX idx_power_hires_cable
    ON power_hires (cable_id, status, starts_on, ends_on);
CREATE INDEX idx_power_hires_status ON power_hires (status, ends_on);
        """,
    ),
    (
        89,
        """
CREATE TABLE water_tanks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    capacity_litres INTEGER NOT NULL
        CHECK (capacity_litres BETWEEN 1 AND 10000000),
    level_litres INTEGER NOT NULL DEFAULT 0
        CHECK (level_litres >= 0),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'maintenance', 'retired')),
    purchase_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (purchase_cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    CHECK (level_litres <= capacity_litres)
);
CREATE INDEX idx_water_tanks_status
    ON water_tanks (status, code);

CREATE TABLE water_pumps (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    tank_id INTEGER NOT NULL REFERENCES water_tanks (id),
    flow_l_min INTEGER NOT NULL
        CHECK (flow_l_min BETWEEN 1 AND 100000),
    pressure_bar_x10 INTEGER NOT NULL
        CHECK (pressure_bar_x10 BETWEEN 1 AND 1000),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'maintenance', 'retired')),
    purchase_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (purchase_cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_water_pumps_tank
    ON water_pumps (tank_id, status);
CREATE INDEX idx_water_pumps_status
    ON water_pumps (status, flow_l_min);

CREATE TABLE water_operators (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    person_id INTEGER NOT NULL REFERENCES people (id),
    role TEXT NOT NULL DEFAULT 'operator'
        CHECK (role IN ('operator', 'responsible_person')),
    certified_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'suspended', 'expired')),
    notes TEXT NOT NULL DEFAULT '',
    CHECK (expires_on > certified_on),
    UNIQUE (person_id, role)
);
CREATE INDEX idx_water_operators_person
    ON water_operators (person_id, role, status);
CREATE INDEX idx_water_operators_expiry
    ON water_operators (status, expires_on);

CREATE TABLE water_plans (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    production_id INTEGER NOT NULL REFERENCES productions (id),
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'risk_assessed',
                          'approved', 'retired')),
    operator_person_id INTEGER REFERENCES people (id),
    stage_area_m2_x10 INTEGER NOT NULL DEFAULT 1000
        CHECK (stage_area_m2_x10 BETWEEN 1 AND 1000000),
    floor_limit_kg_m2_x10 INTEGER NOT NULL DEFAULT 250
        CHECK (floor_limit_kg_m2_x10 BETWEEN 1 AND 10000),
    drainage_l_min INTEGER NOT NULL DEFAULT 0
        CHECK (drainage_l_min BETWEEN 0 AND 100000),
    refill_cost_cents_per_litre INTEGER NOT NULL DEFAULT 1
        CHECK (refill_cost_cents_per_litre BETWEEN 0 AND 10000),
    approved_by TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    CHECK (status <> 'approved' OR approved_by <> '')
);
CREATE INDEX idx_water_plans_production_status
    ON water_plans (production_id, status);
CREATE INDEX idx_water_plans_operator
    ON water_plans (operator_person_id, status);

CREATE TABLE water_rigs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER NOT NULL REFERENCES water_plans (id),
    name TEXT NOT NULL,
    kind TEXT NOT NULL
        CHECK (kind IN ('rain', 'water_curtain', 'fountain',
                        'waterfall', 'mist')),
    pump_id INTEGER NOT NULL REFERENCES water_pumps (id),
    tank_id INTEGER NOT NULL REFERENCES water_tanks (id),
    max_flow_l_min INTEGER NOT NULL
        CHECK (max_flow_l_min BETWEEN 1 AND 100000),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'maintenance', 'retired')),
    purchase_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (purchase_cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_water_rigs_plan
    ON water_rigs (plan_id, kind, status);
CREATE INDEX idx_water_rigs_pump
    ON water_rigs (pump_id, status);
CREATE INDEX idx_water_rigs_tank
    ON water_rigs (tank_id, status);

CREATE TABLE water_cues (
    id INTEGER PRIMARY KEY,
    plan_id INTEGER NOT NULL REFERENCES water_plans (id),
    rig_id INTEGER NOT NULL REFERENCES water_rigs (id),
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    description TEXT NOT NULL,
    flow_l_min INTEGER NOT NULL
        CHECK (flow_l_min BETWEEN 1 AND 100000),
    duration_seconds INTEGER NOT NULL
        CHECK (duration_seconds BETWEEN 1 AND 86400),
    start_offset_seconds INTEGER NOT NULL DEFAULT 0
        CHECK (start_offset_seconds BETWEEN 0 AND 604800),
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE (plan_id, sequence)
);
CREATE INDEX idx_water_cues_plan
    ON water_cues (plan_id, sequence);
CREATE INDEX idx_water_cues_rig
    ON water_cues (rig_id, start_offset_seconds);

CREATE TABLE water_quality_tests (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    tank_id INTEGER NOT NULL REFERENCES water_tanks (id),
    tested_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    tested_by TEXT NOT NULL,
    cfu_per_litre INTEGER NOT NULL
        CHECK (cfu_per_litre BETWEEN 0 AND 10000000),
    temperature_c_x10 INTEGER NOT NULL
        CHECK (temperature_c_x10 BETWEEN -500 AND 1500),
    lab TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    CHECK (expires_on > tested_on)
);
CREATE INDEX idx_water_quality_tank
    ON water_quality_tests (tank_id, tested_on, id);
CREATE INDEX idx_water_quality_expiry
    ON water_quality_tests (expires_on, tank_id);

CREATE TABLE water_dosing (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    tank_id INTEGER NOT NULL REFERENCES water_tanks (id),
    chemical TEXT NOT NULL
        CHECK (chemical IN ('chlorine', 'bromine', 'biocide',
                            'algaecide', 'ph_adjuster', 'other')),
    dose_ml INTEGER NOT NULL
        CHECK (dose_ml BETWEEN 1 AND 1000000),
    tank_volume_litres INTEGER NOT NULL
        CHECK (tank_volume_litres >= 1),
    dosed_on TEXT NOT NULL,
    dosed_by TEXT NOT NULL,
    cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_water_dosing_tank
    ON water_dosing (tank_id, dosed_on, id);
CREATE INDEX idx_water_dosing_chemical
    ON water_dosing (chemical, dosed_on);

CREATE TABLE water_checks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER NOT NULL REFERENCES water_plans (id),
    performance_id INTEGER REFERENCES performances (id),
    kind TEXT NOT NULL
        CHECK (kind IN ('floor_protection', 'drainage_clear',
                        'pump_test', 'e_stop', 'slip_test',
                        'hose_inspection')),
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    checked_at TEXT NOT NULL,
    checked_by TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_water_checks_plan
    ON water_checks (plan_id, kind, checked_at, id);
CREATE INDEX idx_water_checks_performance
    ON water_checks (performance_id, kind, checked_at, id);

CREATE TABLE water_usage (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER NOT NULL REFERENCES water_plans (id),
    performance_id INTEGER NOT NULL REFERENCES performances (id),
    tank_id INTEGER NOT NULL REFERENCES water_tanks (id),
    litres_used INTEGER NOT NULL CHECK (litres_used >= 1),
    refill_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (refill_cost_cents >= 0),
    tank_level_before_litres INTEGER NOT NULL
        CHECK (tank_level_before_litres >= 0),
    tank_level_after_litres INTEGER NOT NULL
        CHECK (tank_level_after_litres >= 0),
    recorded_on TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    CHECK (tank_level_after_litres
           = tank_level_before_litres - litres_used),
    UNIQUE (plan_id, performance_id, tank_id)
);
CREATE INDEX idx_water_usage_plan
    ON water_usage (plan_id, performance_id);
CREATE INDEX idx_water_usage_performance
    ON water_usage (performance_id, plan_id);
CREATE INDEX idx_water_usage_tank
    ON water_usage (tank_id, recorded_on);

CREATE TABLE water_incidents (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER REFERENCES water_plans (id),
    tank_id INTEGER REFERENCES water_tanks (id),
    pump_id INTEGER REFERENCES water_pumps (id),
    rig_id INTEGER REFERENCES water_rigs (id),
    reported_by TEXT NOT NULL,
    severity TEXT NOT NULL
        CHECK (severity IN ('low', 'medium', 'high',
                            'critical')),
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'under_review', 'resolved')),
    resolution TEXT NOT NULL DEFAULT '',
    resolved_by TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    CHECK (plan_id IS NOT NULL OR tank_id IS NOT NULL
           OR pump_id IS NOT NULL OR rig_id IS NOT NULL),
    CHECK ((tank_id IS NOT NULL) + (pump_id IS NOT NULL)
           + (rig_id IS NOT NULL) <= 1),
    CHECK (status <> 'resolved'
           OR (resolution <> '' AND resolved_by <> ''))
);
CREATE INDEX idx_water_incidents_plan
    ON water_incidents (plan_id, status, severity);
CREATE INDEX idx_water_incidents_tank
    ON water_incidents (tank_id, status, severity);
CREATE INDEX idx_water_incidents_pump
    ON water_incidents (pump_id, status, severity);
CREATE INDEX idx_water_incidents_rig
    ON water_incidents (rig_id, status, severity);
CREATE INDEX idx_water_incidents_status
    ON water_incidents (status, severity);

CREATE TABLE water_maintenance (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    tank_id INTEGER REFERENCES water_tanks (id),
    pump_id INTEGER REFERENCES water_pumps (id),
    rig_id INTEGER REFERENCES water_rigs (id),
    kind TEXT NOT NULL
        CHECK (kind IN ('repair', 'inspection', 'cleaning',
                        'descale', 'pump_service', 'filter_change',
                        'seal_replacement')),
    status TEXT NOT NULL DEFAULT 'scheduled'
        CHECK (status IN ('scheduled', 'in_progress', 'done',
                          'cancelled')),
    scheduled_on TEXT NOT NULL,
    completed_on TEXT,
    cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cost_cents >= 0),
    technician TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    CHECK ((tank_id IS NOT NULL) + (pump_id IS NOT NULL)
           + (rig_id IS NOT NULL) = 1),
    CHECK (status <> 'done' OR completed_on IS NOT NULL)
);
CREATE INDEX idx_water_maintenance_tank
    ON water_maintenance (tank_id, status, scheduled_on);
CREATE INDEX idx_water_maintenance_pump
    ON water_maintenance (pump_id, status, scheduled_on);
CREATE INDEX idx_water_maintenance_rig
    ON water_maintenance (rig_id, status, scheduled_on);
CREATE INDEX idx_water_maintenance_kind
    ON water_maintenance (kind, status, completed_on);

CREATE TABLE water_hires (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    tank_id INTEGER REFERENCES water_tanks (id),
    pump_id INTEGER REFERENCES water_pumps (id),
    rig_id INTEGER REFERENCES water_rigs (id),
    hirer TEXT NOT NULL,
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (fee_cents >= 0),
    deposit_cents INTEGER NOT NULL DEFAULT 0
        CHECK (deposit_cents >= 0),
    status TEXT NOT NULL DEFAULT 'booked'
        CHECK (status IN ('booked', 'out', 'returned',
                          'cancelled')),
    condition_out TEXT NOT NULL DEFAULT 'good'
        CHECK (condition_out IN ('good', 'worn', 'damaged')),
    condition_in TEXT
        CHECK (condition_in IS NULL
               OR condition_in IN ('good', 'worn', 'damaged')),
    notes TEXT NOT NULL DEFAULT '',
    CHECK ((tank_id IS NOT NULL) + (pump_id IS NOT NULL)
           + (rig_id IS NOT NULL) = 1),
    CHECK (ends_on >= starts_on)
);
CREATE INDEX idx_water_hires_tank
    ON water_hires (tank_id, status, starts_on, ends_on);
CREATE INDEX idx_water_hires_pump
    ON water_hires (pump_id, status, starts_on, ends_on);
CREATE INDEX idx_water_hires_rig
    ON water_hires (rig_id, status, starts_on, ends_on);
CREATE INDEX idx_water_hires_status
    ON water_hires (status, ends_on);
        """,
    ),
    (
        90,
        """
CREATE TABLE flying_systems (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL
        CHECK (kind IN ('track', 'manual_winch',
                        'motorised_winch', 'drum')),
    track_length_m_x10 INTEGER NOT NULL DEFAULT 0
        CHECK (track_length_m_x10 BETWEEN 0 AND 1000000),
    drum_diameter_mm INTEGER NOT NULL DEFAULT 0
        CHECK (drum_diameter_mm BETWEEN 0 AND 100000),
    rated_capacity_kg_x10 INTEGER NOT NULL
        CHECK (rated_capacity_kg_x10 BETWEEN 1 AND 1000000),
    max_speed_m_s_x100 INTEGER NOT NULL
        CHECK (max_speed_m_s_x100 BETWEEN 1 AND 100000),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'maintenance',
                          'quarantined', 'retired')),
    inspection_due_on TEXT NOT NULL,
    purchase_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (purchase_cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    CHECK (kind <> 'track' OR track_length_m_x10 >= 1),
    CHECK (kind <> 'drum' OR drum_diameter_mm >= 1)
);
CREATE INDEX idx_flying_systems_status
    ON flying_systems (status, kind, code);
CREATE INDEX idx_flying_systems_inspection
    ON flying_systems (inspection_due_on, status);

CREATE TABLE flying_hardware (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    serial TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL
        CHECK (kind IN ('harness', 'carrier', 'shackle',
                        'swivel', 'wire_rope', 'pulley',
                        'connector')),
    rated_load_kg_x10 INTEGER NOT NULL
        CHECK (rated_load_kg_x10 BETWEEN 1 AND 1000000),
    manufactured_on TEXT NOT NULL,
    max_age_years INTEGER NOT NULL DEFAULT 10
        CHECK (max_age_years BETWEEN 1 AND 100),
    max_cycles INTEGER NOT NULL DEFAULT 5000
        CHECK (max_cycles BETWEEN 1 AND 10000000),
    cycles_used INTEGER NOT NULL DEFAULT 0
        CHECK (cycles_used BETWEEN 0 AND 10000000),
    inspection_expires_on TEXT NOT NULL,
    size_label TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'maintenance',
                          'quarantined', 'retired')),
    purchase_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (purchase_cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    CHECK (cycles_used <= max_cycles),
    CHECK (inspection_expires_on > manufactured_on),
    CHECK (kind <> 'harness' OR size_label <> '')
);
CREATE INDEX idx_flying_hardware_status
    ON flying_hardware (status, kind, code);
CREATE INDEX idx_flying_hardware_inspection
    ON flying_hardware (inspection_expires_on, status);

CREATE TABLE flying_operators (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    person_id INTEGER NOT NULL REFERENCES people (id),
    role TEXT NOT NULL DEFAULT 'operator'
        CHECK (role IN ('operator', 'rigger')),
    certified_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'suspended', 'expired')),
    notes TEXT NOT NULL DEFAULT '',
    CHECK (expires_on > certified_on),
    UNIQUE (person_id, role)
);
CREATE INDEX idx_flying_operators_person
    ON flying_operators (person_id, role, status);
CREATE INDEX idx_flying_operators_expiry
    ON flying_operators (status, expires_on);

CREATE TABLE flying_plots (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    production_id INTEGER NOT NULL REFERENCES productions (id),
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'risk_assessed',
                          'approved', 'retired')),
    safety_factor_x10 INTEGER NOT NULL DEFAULT 50
        CHECK (safety_factor_x10 BETWEEN 10 AND 200),
    ceiling_height_m_x10 INTEGER NOT NULL DEFAULT 150
        CHECK (ceiling_height_m_x10 BETWEEN 1 AND 10000),
    operator_person_id INTEGER REFERENCES people (id),
    rigger_person_id INTEGER REFERENCES people (id),
    approved_by TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    CHECK (status <> 'approved' OR approved_by <> ''),
    CHECK (operator_person_id IS NULL
           OR rigger_person_id IS NULL
           OR operator_person_id <> rigger_person_id)
);
CREATE INDEX idx_flying_plots_production_status
    ON flying_plots (production_id, status);
CREATE INDEX idx_flying_plots_operator
    ON flying_plots (operator_person_id, status);
CREATE INDEX idx_flying_plots_rigger
    ON flying_plots (rigger_person_id, status);

CREATE TABLE flying_performers (
    id INTEGER PRIMARY KEY,
    plot_id INTEGER NOT NULL REFERENCES flying_plots (id),
    person_id INTEGER NOT NULL REFERENCES people (id),
    harness_id INTEGER NOT NULL REFERENCES flying_hardware (id),
    weight_kg_x10 INTEGER NOT NULL
        CHECK (weight_kg_x10 BETWEEN 1 AND 10000),
    costume_allowance_kg_x10 INTEGER NOT NULL DEFAULT 0
        CHECK (costume_allowance_kg_x10 BETWEEN 0 AND 10000),
    fit_checked_on TEXT NOT NULL,
    fit_result TEXT NOT NULL DEFAULT 'pass'
        CHECK (fit_result IN ('pass', 'fail')),
    fit_checked_by TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'withdrawn')),
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE (plot_id, person_id)
);
CREATE INDEX idx_flying_performers_plot
    ON flying_performers (plot_id, status);
CREATE INDEX idx_flying_performers_person
    ON flying_performers (person_id, status);
CREATE INDEX idx_flying_performers_harness
    ON flying_performers (harness_id, status);

CREATE TABLE flying_cues (
    id INTEGER PRIMARY KEY,
    plot_id INTEGER NOT NULL REFERENCES flying_plots (id),
    performer_id INTEGER NOT NULL
        REFERENCES flying_performers (id),
    system_id INTEGER NOT NULL REFERENCES flying_systems (id),
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    description TEXT NOT NULL,
    travel_m_x10 INTEGER NOT NULL DEFAULT 0
        CHECK (travel_m_x10 BETWEEN 0 AND 1000000),
    height_m_x10 INTEGER NOT NULL
        CHECK (height_m_x10 BETWEEN 1 AND 10000),
    peak_speed_m_s_x100 INTEGER NOT NULL
        CHECK (peak_speed_m_s_x100 BETWEEN 1 AND 100000),
    ramp_seconds_x10 INTEGER NOT NULL DEFAULT 10
        CHECK (ramp_seconds_x10 BETWEEN 1 AND 100000),
    duration_seconds INTEGER NOT NULL
        CHECK (duration_seconds BETWEEN 1 AND 86400),
    start_offset_seconds INTEGER NOT NULL DEFAULT 0
        CHECK (start_offset_seconds BETWEEN 0 AND 604800),
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE (plot_id, sequence)
);
CREATE INDEX idx_flying_cues_plot
    ON flying_cues (plot_id, sequence);
CREATE INDEX idx_flying_cues_performer
    ON flying_cues (performer_id, start_offset_seconds);
CREATE INDEX idx_flying_cues_system
    ON flying_cues (system_id, start_offset_seconds);

CREATE TABLE flying_cue_hardware (
    id INTEGER PRIMARY KEY,
    cue_id INTEGER NOT NULL REFERENCES flying_cues (id),
    hardware_id INTEGER NOT NULL
        REFERENCES flying_hardware (id),
    role TEXT NOT NULL DEFAULT 'primary'
        CHECK (role IN ('primary', 'backup')),
    UNIQUE (cue_id, hardware_id)
);
CREATE INDEX idx_flying_cue_hardware_cue
    ON flying_cue_hardware (cue_id, role);
CREATE INDEX idx_flying_cue_hardware_hardware
    ON flying_cue_hardware (hardware_id, cue_id);

CREATE TABLE flying_signoffs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plot_id INTEGER NOT NULL REFERENCES flying_plots (id),
    performer_id INTEGER NOT NULL
        REFERENCES flying_performers (id),
    stage TEXT NOT NULL
        CHECK (stage IN ('ground', 'low', 'full')),
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    height_m_x10 INTEGER NOT NULL
        CHECK (height_m_x10 BETWEEN 0 AND 10000),
    signed_on TEXT NOT NULL,
    signed_by TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    CHECK (stage <> 'ground' OR height_m_x10 = 0),
    CHECK (stage <> 'low'
           OR height_m_x10 BETWEEN 1 AND 20),
    CHECK (stage <> 'full' OR height_m_x10 > 20)
);
CREATE INDEX idx_flying_signoffs_performer
    ON flying_signoffs (performer_id, stage, signed_on, id);
CREATE INDEX idx_flying_signoffs_plot
    ON flying_signoffs (plot_id, stage);

CREATE TABLE flying_checks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plot_id INTEGER NOT NULL REFERENCES flying_plots (id),
    performance_id INTEGER REFERENCES performances (id),
    kind TEXT NOT NULL
        CHECK (kind IN ('harness_check', 'track_clear',
                        'winch_test', 'e_stop', 'comms',
                        'rescue_plan')),
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    checked_at TEXT NOT NULL,
    checked_by TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_flying_checks_plot
    ON flying_checks (plot_id, kind, checked_at, id);
CREATE INDEX idx_flying_checks_performance
    ON flying_checks (performance_id, kind, checked_at, id);

CREATE TABLE flying_flights (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plot_id INTEGER NOT NULL REFERENCES flying_plots (id),
    performance_id INTEGER NOT NULL
        REFERENCES performances (id),
    flights_count INTEGER NOT NULL DEFAULT 1
        CHECK (flights_count BETWEEN 1 AND 10000),
    operator_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (operator_fee_cents >= 0),
    recorded_on TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE (plot_id, performance_id)
);
CREATE INDEX idx_flying_flights_plot
    ON flying_flights (plot_id, performance_id);
CREATE INDEX idx_flying_flights_performance
    ON flying_flights (performance_id, plot_id);

CREATE TABLE flying_incidents (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plot_id INTEGER REFERENCES flying_plots (id),
    system_id INTEGER REFERENCES flying_systems (id),
    hardware_id INTEGER REFERENCES flying_hardware (id),
    reported_by TEXT NOT NULL,
    severity TEXT NOT NULL
        CHECK (severity IN ('low', 'medium', 'high',
                            'critical')),
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'under_review', 'resolved')),
    resolution TEXT NOT NULL DEFAULT '',
    resolved_by TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    CHECK (plot_id IS NOT NULL OR system_id IS NOT NULL
           OR hardware_id IS NOT NULL),
    CHECK ((system_id IS NOT NULL)
           + (hardware_id IS NOT NULL) <= 1),
    CHECK (status <> 'resolved'
           OR (resolution <> '' AND resolved_by <> ''))
);
CREATE INDEX idx_flying_incidents_plot
    ON flying_incidents (plot_id, status, severity);
CREATE INDEX idx_flying_incidents_system
    ON flying_incidents (system_id, status, severity);
CREATE INDEX idx_flying_incidents_hardware
    ON flying_incidents (hardware_id, status, severity);
CREATE INDEX idx_flying_incidents_status
    ON flying_incidents (status, severity);

CREATE TABLE flying_maintenance (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    system_id INTEGER REFERENCES flying_systems (id),
    hardware_id INTEGER REFERENCES flying_hardware (id),
    kind TEXT NOT NULL
        CHECK (kind IN ('inspection', 'repair',
                        'wire_replacement', 'harness_service',
                        'winch_service', 'track_service')),
    status TEXT NOT NULL DEFAULT 'scheduled'
        CHECK (status IN ('scheduled', 'in_progress', 'done',
                          'cancelled')),
    scheduled_on TEXT NOT NULL,
    completed_on TEXT,
    cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cost_cents >= 0),
    technician TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    CHECK ((system_id IS NOT NULL)
           + (hardware_id IS NOT NULL) = 1),
    CHECK (status <> 'done' OR completed_on IS NOT NULL)
);
CREATE INDEX idx_flying_maintenance_system
    ON flying_maintenance (system_id, status, scheduled_on);
CREATE INDEX idx_flying_maintenance_hardware
    ON flying_maintenance (hardware_id, status, scheduled_on);
CREATE INDEX idx_flying_maintenance_kind
    ON flying_maintenance (kind, status, completed_on);

CREATE TABLE flying_hires (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    system_id INTEGER REFERENCES flying_systems (id),
    hardware_id INTEGER REFERENCES flying_hardware (id),
    hirer TEXT NOT NULL,
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (fee_cents >= 0),
    deposit_cents INTEGER NOT NULL DEFAULT 0
        CHECK (deposit_cents >= 0),
    status TEXT NOT NULL DEFAULT 'booked'
        CHECK (status IN ('booked', 'out', 'returned',
                          'cancelled')),
    condition_out TEXT NOT NULL DEFAULT 'good'
        CHECK (condition_out IN ('good', 'worn', 'damaged')),
    condition_in TEXT
        CHECK (condition_in IS NULL
               OR condition_in IN ('good', 'worn', 'damaged')),
    notes TEXT NOT NULL DEFAULT '',
    CHECK ((system_id IS NOT NULL)
           + (hardware_id IS NOT NULL) = 1),
    CHECK (ends_on >= starts_on)
);
CREATE INDEX idx_flying_hires_system
    ON flying_hires (system_id, status, starts_on, ends_on);
CREATE INDEX idx_flying_hires_hardware
    ON flying_hires (hardware_id, status, starts_on, ends_on);
CREATE INDEX idx_flying_hires_status
    ON flying_hires (status, ends_on);
        """,
    ),
]

SCHEMA_VERSION = MIGRATIONS[-1][0]


def default_db_path() -> Path:
    """Where the database lives when ``--db`` is not given."""
    override = os.environ.get("CUELIGHT_DB")
    if override:
        return Path(override)
    return Path.home() / ".cuelight" / "cuelight.db"


def connect(path: Path) -> sqlite3.Connection:
    """Open (creating if needed) the database and migrate it."""
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
        existed = path.exists()
        conn = sqlite3.connect(path, isolation_level=None)
        if not existed:
            os.chmod(path, 0o600)
    else:
        conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        migrate(conn)
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise ValidationError(f"cannot open database {path}: {exc}", code="bad_db") from None
    return conn


def current_version(conn: sqlite3.Connection) -> int:
    """Return the applied schema version (0 for a fresh database)."""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_meta'"
    ).fetchone()
    if row is None:
        return 0
    found = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    return int(found["value"]) if found is not None else 0


def migrate(conn: sqlite3.Connection) -> int:
    """Apply every pending migration in order; return the new version."""
    version = current_version(conn)
    if version > SCHEMA_VERSION:
        raise ValidationError(
            f"database schema {version} is newer than this build ({SCHEMA_VERSION})",
            code="schema_too_new",
        )
    if version == 0 and MIGRATIONS:
        # A fresh database has no intermediate state worth preserving, so
        # every migration lands in one transaction: one fsync instead of
        # one per migration, and a failure leaves no half-built schema.
        # Upgrades of an existing database keep the per-migration path
        # below, so each step still commits (and can be resumed) alone.
        body = "\n".join(script for _number, script in MIGRATIONS)
        stamp = (
            "INSERT INTO schema_meta (key, value) "
            f"VALUES ('schema_version', '{SCHEMA_VERSION}') "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value;"
        )
        try:
            conn.executescript(f"BEGIN IMMEDIATE;\n{body}\n{stamp}\nCOMMIT;")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return SCHEMA_VERSION
    for number, script in MIGRATIONS:
        if number <= version:
            continue
        # executescript implicitly commits any open transaction first, so
        # the transaction lives inside the script itself; the version row
        # commits atomically with the schema change.
        stamp = (
            "INSERT INTO schema_meta (key, value) "
            f"VALUES ('schema_version', '{number}') "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value;"
        )
        try:
            conn.executescript(f"BEGIN IMMEDIATE;\n{script}\n{stamp}\nCOMMIT;")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        version = number
    return version


@contextmanager
def mutate(conn: sqlite3.Connection) -> Iterator[None]:
    """Run a mutation atomically under ``BEGIN IMMEDIATE``.

    A failing ``COMMIT`` (for example a deferred foreign-key
    violation surfacing only at commit time) attempts a
    ``ROLLBACK`` before re-raising, so the connection is never
    left holding an open transaction after the error.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    try:
        conn.execute("COMMIT")
    except BaseException:
        with suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        raise


def row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    """Convert a row to a plain dict (or pass ``None`` through)."""
    return dict(row) if row is not None else None


def rows_list(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    """Convert rows to plain dicts for rendering / JSON."""
    return [dict(row) for row in rows]
