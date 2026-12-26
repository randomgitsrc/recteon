"""Backward-compatible facade for the decomposed recteon.services.entry package."""

# contract: G11-C5

from recteon.services.entry import (
    _UNSET,
    SLUG_PATTERN,
    EntryService,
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
