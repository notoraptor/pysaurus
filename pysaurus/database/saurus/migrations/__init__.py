"""Versioned migration system for the Saurus SQL database.

Each migration module must expose a ``migrate(db)`` function that receives
a :class:`~skullite.Skullite` instance and applies schema changes.

Migrations are keyed by their *target* version: migration N brings the
database from version N-1 to version N.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from skullite import Skullite

from pysaurus.database.saurus.migrations import (
    m0002_baseline,
    m0003_stored_filename_columns,
    m0004_generalize_leading_dots,
    m0005_bool_properties_are_unique,
    m0006_normalize_mount_points,
    m0007_display_geometry,
    m0008_date_added,
    m0009_database_settings,
    m0010_copy_overwrites_unique,
    m0011_saved_search,
    m0012_mtime_utc_offset,
)

# Registry: target_version -> migrate(db) function.
# Migrations run in order for every version between current+1 and LATEST_VERSION.
MIGRATIONS: dict[int, Callable[[Skullite], None]] = {
    2: m0002_baseline.migrate,
    3: m0003_stored_filename_columns.migrate,
    4: m0004_generalize_leading_dots.migrate,
    5: m0005_bool_properties_are_unique.migrate,
    6: m0006_normalize_mount_points.migrate,
    7: m0007_display_geometry.migrate,
    8: m0008_date_added.migrate,
    9: m0009_database_settings.migrate,
    10: m0010_copy_overwrites_unique.migrate,
    11: m0011_saved_search.migrate,
    12: m0012_mtime_utc_offset.migrate,
}

LATEST_VERSION: int = max(MIGRATIONS)
