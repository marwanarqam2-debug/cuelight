"""Schema migrations 71-80 (append-only).

Each entry is (version, SQL script). A shipped migration never
changes; new schema arrives as the next numbered migration in
the newest module. See ``cuelight.schema`` for the full list.
"""

from __future__ import annotations

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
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
]
