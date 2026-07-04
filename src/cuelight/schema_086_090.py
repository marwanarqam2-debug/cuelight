"""Schema migrations 86-90 (append-only).

Each entry is (version, SQL script). A shipped migration never
changes; new schema arrives as the next numbered migration in
the newest module. See ``cuelight.schema`` for the full list.
"""

from __future__ import annotations

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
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
