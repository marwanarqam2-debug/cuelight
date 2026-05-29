"""Schema migrations 21-30 (append-only).

Each entry is (version, SQL script). A shipped migration never
changes; new schema arrives as the next numbered migration in
the newest module. See ``cuelight.schema`` for the full list.
"""

from __future__ import annotations

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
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
]
