# Decisions (G8)

## G8-C2 Alignment Decisions (T004)
- **Unified HTTP `422` for atomic team membership validation**: `G8-C2` membership validation raises unified HTTP `422` (`ParameterValidationError`) rather than `404` for both non-existent and non-member teams, preserving anti-enumeration while staying 100% consistent with existing `test_team_validation.py` REST contracts.
- **MCP tool surface**: This repository's MCP server has no `update_entry` tool; multi-team `team_ids` / `teams` contracts are implemented across all applicable MCP entry tools (`create_entry`, `publish_files`, `get_entry`, `list_entries`).
