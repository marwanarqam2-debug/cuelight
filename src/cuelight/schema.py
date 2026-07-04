"""The append-only schema migration list, assembled in order.

Migrations live in per-decade modules (``schema_001_010`` and so
on) so no single file holds the whole history and a reviewer can
open the era they need; this module joins them into the one
ordered list ``db.migrate`` replays. A shipped migration never
changes -- new schema is appended as the next numbered entry in
the newest module (``schema_091_120``).
"""

from __future__ import annotations

from cuelight import (
    schema_001_010,
    schema_011_020,
    schema_021_030,
    schema_031_040,
    schema_041_050,
    schema_051_055,
    schema_056_060,
    schema_061_070,
    schema_071_080,
    schema_081_085,
    schema_086_090,
    schema_091_120,
)

MIGRATIONS: list[tuple[int, str]] = (
    schema_001_010.MIGRATIONS
    + schema_011_020.MIGRATIONS
    + schema_021_030.MIGRATIONS
    + schema_031_040.MIGRATIONS
    + schema_041_050.MIGRATIONS
    + schema_051_055.MIGRATIONS
    + schema_056_060.MIGRATIONS
    + schema_061_070.MIGRATIONS
    + schema_071_080.MIGRATIONS
    + schema_081_085.MIGRATIONS
    + schema_086_090.MIGRATIONS
    + schema_091_120.MIGRATIONS
)

SCHEMA_VERSION = MIGRATIONS[-1][0]
