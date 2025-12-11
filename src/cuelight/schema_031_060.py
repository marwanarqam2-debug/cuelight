"""Schema migrations 31-60 (append-only).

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
]
