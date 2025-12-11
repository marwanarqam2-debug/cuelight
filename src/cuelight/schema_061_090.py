"""Schema migrations 61-90 (append-only).

Each entry is (version, SQL script). A shipped migration never
changes; new schema arrives as the next numbered migration in
the newest module. See ``cuelight.schema`` for the full list.
"""

from __future__ import annotations

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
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
