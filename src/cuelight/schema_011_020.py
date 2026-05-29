"""Schema migrations 11-20 (append-only).

Each entry is (version, SQL script). A shipped migration never
changes; new schema arrives as the next numbered migration in
the newest module. See ``cuelight.schema`` for the full list.
"""

from __future__ import annotations

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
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
]
