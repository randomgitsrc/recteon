# G5 Handoff — Final Closure (Recteon v0.1.5)

- **Baseline**: `v0.1.4` (`a410c7055c49c28f39cc7d3e4241268dfb2b20d5`)
- **Final Remediation**: Unified credential `default_visibility` / `default_team_id` resolution via `resolve_effective_credential_defaults` across `EntryService`, `hydrate_credential` / `get_profile`, OAuth consent/grants, and API keys; enforced partial single-field update consistency without resurrecting stale `default_team_id`; respected explicit caller `is_public` intent when `team_id` is omitted; preserved non-expanding fallback on legacy conflicting rows.
- **Verification**: Isolated-DB regression tests (`test_g5_policy_consistency.py`) for both API Keys and OAuth Grants plus full G4/G5/auth/OAuth regression suites, `hygiene_check.py --strict-contracts`, `make pre-push`, and full remote CI.
- **Release**: `v0.1.5` (`mcp_server` unchanged at `0.1.2`); `v0.1.4` tag preserved untouched.
