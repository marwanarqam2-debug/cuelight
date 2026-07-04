"""Schema migrations 56-60 (append-only).

Each entry is (version, SQL script). A shipped migration never
changes; new schema arrives as the next numbered migration in
the newest module. See ``cuelight.schema`` for the full list.
"""

from __future__ import annotations

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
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
