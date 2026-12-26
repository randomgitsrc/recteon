"""Entry service package composed from focused domain mixins."""

# contract: G11-C5

from __future__ import annotations

from recteon.config import RecteonConfig
from recteon.storage import StorageManager

from .create import EntryCreateMixin
from .helpers import (
    _UNSET,
    SLUG_PATTERN,
    _clean_relative_segments,
    _fallback_credential,
    _files_of_entry_query,
    _normalize_primary_path,
    _resolve_primary_file_flags,
    can_read_entry,
    logger,
    normalize_entry_file_identity,
    team_visible_expr,
    validate_unique_entry_file_paths,
)
from .lifecycle import EntryLifecycleMixin
from .queries import EntryQueryMixin
from .teams_and_files import EntryTeamsAndFilesMixin


class EntryService(
    EntryCreateMixin,
    EntryQueryMixin,
    EntryLifecycleMixin,
    EntryTeamsAndFilesMixin,
):
    """Service for entry CRUD operations and queries."""

    def __init__(
        self,
        engine,
        storage: StorageManager,
        config: RecteonConfig,
        read_tracking_service=None,
        share_service=None,
    ):
        self.engine = engine
        self.storage = storage
        self.config = config
        self._read_tracking_service = read_tracking_service
        self._share_service = share_service



__all__ = [
    "EntryService",
    "SLUG_PATTERN",
    "_UNSET",
    "_clean_relative_segments",
    "_fallback_credential",
    "_files_of_entry_query",
    "_normalize_primary_path",
    "_resolve_primary_file_flags",
    "can_read_entry",
    "logger",
    "normalize_entry_file_identity",
    "team_visible_expr",
    "validate_unique_entry_file_paths",
]
