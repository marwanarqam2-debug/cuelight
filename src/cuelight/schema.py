"""The append-only schema migration list, assembled in order.

Migrations live in per-era modules (``schema_001_030`` and so on)
so no single file holds the whole history; this module joins them
into the one ordered list ``db.migrate`` replays. A shipped
migration never changes -- new schema is appended as the next
numbered entry in the newest era module.
"""

from __future__ import annotations

from cuelight import schema_001_030, schema_031_060, schema_061_090, schema_091_120

MIGRATIONS: list[tuple[int, str]] = (
    schema_001_030.MIGRATIONS
    + schema_031_060.MIGRATIONS
    + schema_061_090.MIGRATIONS
    + schema_091_120.MIGRATIONS
)

SCHEMA_VERSION = MIGRATIONS[-1][0]
