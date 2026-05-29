"""Schema migrations 31-40 (append-only).

Each entry is (version, SQL script). A shipped migration never
changes; new schema arrives as the next numbered migration in
the newest module. See ``cuelight.schema`` for the full list.
"""

from __future__ import annotations

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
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
]
