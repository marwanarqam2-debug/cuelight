"""Schema migrations 81-85 (append-only).

Each entry is (version, SQL script). A shipped migration never
changes; new schema arrives as the next numbered migration in
the newest module. See ``cuelight.schema`` for the full list.
"""

from __future__ import annotations

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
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
]
