"""Schema migrations 41-50 (append-only).

Each entry is (version, SQL script). A shipped migration never
changes; new schema arrives as the next numbered migration in
the newest module. See ``cuelight.schema`` for the full list.
"""

from __future__ import annotations

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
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
]
