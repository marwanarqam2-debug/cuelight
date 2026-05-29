"""Schema migrations 61-70 (append-only).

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
]
