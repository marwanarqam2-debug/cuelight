"""Schema migrations 51-55 (append-only).

Each entry is (version, SQL script). A shipped migration never
changes; new schema arrives as the next numbered migration in
the newest module. See ``cuelight.schema`` for the full list.
"""

from __future__ import annotations

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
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
]
