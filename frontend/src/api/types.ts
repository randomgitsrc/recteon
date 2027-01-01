// Raw API response types (may differ from domain types)

// For list entries endpoint - simplified response
export interface EntryListItemResponse {
  id: number
  slug: string
  summary: string
  tags: string[]
  status: string
  file_count: number
  is_public: boolean
  owner_id: number | null
  username: string | null
  expires_at: string | null
  archived_at: string | null
  created_at: string
  updated_at: string
  team_id?: number | null
  team?: TeamRaw | null
  teams?: TeamRaw[]
  star_count?: number
  is_starred?: boolean
  countdown?: CountdownResponse | null
  origin?: import('@/types').OriginSummary | null
}
 
// For get entry endpoint - full response with files
export interface ReadStatsResponse {
  total_count: number
  unique_readers: number
  by_channel: Record<string, number>
  last_read_at: string | null
}

export interface TeamRaw {
  slug: string
  name: string
}

export interface EntryResponse {
  id: number
  slug: string
  summary: string
  tags: string[]
  status: string
  files: FileResponse[]
  is_public: boolean
  owner_id: number | null
  username: string | null
  expires_at: string | null
  archived_at: string | null
  created_at: string
  updated_at: string
  team_id?: number | null
  team?: TeamRaw | null
  teams?: TeamRaw[]
  share_context?: {
    is_share_access: boolean
    shared_by: string | null
  } | null
  revoked_shares?: number | null
  read_stats?: ReadStatsResponse | null
  star_count?: number
  is_starred?: boolean
  countdown?: CountdownResponse | null
  origin?: import('@/types').EntryOrigin | null
  audit_events?: import('@/types').EntryAuditEvent[]
  entry_uid?: string | null
  head_version?: number
  resolved_version?: number | null
  is_historical?: boolean
  audience_generation?: number
  team_history_start_version?: number
  pinned_url?: string | null
}

export interface CountdownResponse {
  status: string
  remaining_days: number
  archive_delete_at: string | null
}

export interface FileResponse {
  id: number
  path: string | null
  filename: string
  language: string | null
  is_binary: boolean
  size: number
  line_count: number
  is_primary?: boolean
}

export interface EntryListApiResponse {
  items: EntryListItemResponse[]
  total: number
  page: number
  per_page: number
  owner_found?: boolean | null
}

// Auth API response types
export interface AuthApiResponse {
  access_token: string
  token_type: string
  user: UserApiResponse
}

export interface UserApiResponse {
  id: number
  username: string
  display_name: string | null
  is_active: boolean
  is_admin: boolean
  created_at: string
  disabled_at: string | null
  disabled_by: number | null
}

export interface UserListApiResponse {
  items: UserApiResponse[]
  total: number
  page: number
  per_page: number
}

// API Key API response types
export interface ApiKeyResponse {
  id: number
  name: string
  key_prefix: string
  expires_at: string | null
  last_used_at: string | null
  last_tool_name?: string | null
  created_at: string
  display_label?: string | null
  agent_key?: string | null
  client_type?: string | null
  notes?: string | null
  default_team_id?: number | string | null
  default_team_slug?: string | null
  default_visibility?: 'private' | 'team' | 'public' | null
  delete_policy?: 'any' | 'own_only' | 'disabled' | null
  scopes?: string[] | null
  stats?: import('@/types').CredentialActivityStats
}

export interface ApiKeyCreateResponse {
  id: number
  name: string
  key: string
  key_prefix: string
  expires_at: string | null
  created_at: string
}

export interface ApiKeyListApiResponse {
  items: ApiKeyResponse[]
}

// Diagram config response types
export interface DiagramConfigResponse {
  sanitize_enabled: boolean
}

// Share API response types
export interface ShareResponse {
  id: number
  token_prefix: string
  expires_at: string | null
  max_views: number | null
  view_count: number
  created_by: number
  created_at: string
  revoked_at: string | null
  pinned_version?: number | null
}

export interface ShareCreateResponse extends ShareResponse {
  share_url: string
}

export interface ShareListApiResponse {
  shares: ShareResponse[]
  total: number
}

// Star API response types
export interface StarApiResponse {
  star_count: number
  is_starred: boolean
  already_starred?: boolean
  created_at?: string | null
}

export interface StarListItemResponse {
  type: 'entry'
  entry_id: number
  slug: string
  summary: string | null
  status: string
  is_public: boolean
  owner_id: number | null
  username: string | null
  starred_at: string
  star_count: number
  is_starred: boolean
  expires_at: string | null
  archived_at: string | null
  team_id?: number | null
  team?: TeamRaw | null
  teams?: TeamRaw[]
  countdown: CountdownResponse | null
  tombstone: null
}

export interface TombstoneNestedResponse {
  id: number
  entry_id: number | null
  slug: string
  title: string
  cover: string | null
  deleted_by: string
  deleted_at: string
  reason: 'author_deleted' | 'expired'
}

export interface TombstoneItemResponse {
  type: 'tombstone'
  entry_id: number
  slug: string
  summary: string | null
  starred_at: string
  tombstone: TombstoneNestedResponse
}

export interface StarListApiResponse {
  items: (StarListItemResponse | TombstoneItemResponse)[]
  total: number
}

export interface RemoveStarsResponse {
  removed: number
}

// Create entry API types (POST /entries)
export interface CreateEntryFilePayload {
  filename: string
  path?: string
  content?: string
  content_base64?: string
}

export interface CreateEntryRequestPayload {
  summary: string
  slug?: string
  tags?: string[]
  is_public?: boolean
  team_id?: string | null
  team_ids?: string[]
  expires_in?: string
  files: CreateEntryFilePayload[]
  idempotency_key?: string | null
}

export interface CreateEntryApiResponse {
  id: number
  slug: string
  url: string
  is_public: boolean
  owner_id: number | null
  expires_at: string | null
  created_at: string
  files: FileResponse[]
}

export interface PublicLimitsApiResponse {
  default_expires_in: string
  max_file_size: number
  max_entry_files: number
  max_entry_size: number
  max_slug_length: number
  max_summary_length: number
  max_user_entries?: number
  max_user_files?: number
  max_user_storage_bytes?: number
}

export interface UserQuotaApiResponse {
  used_entries: number
  max_entries: number
  used_files: number
  max_files: number
  used_storage_bytes: number
  max_storage_bytes: number
}

// Team API response types
export interface TeamSummaryResponse {
  slug: string
  name: string
  member_count: number
}

export interface TeamMemberResponse {
  id: number
  username: string
}

export interface TeamDetailResponse extends TeamSummaryResponse {
  owner_username: string
  members: TeamMemberResponse[]
}

export interface TeamListApiResponse {
  owned: TeamSummaryResponse[]
  joined: TeamSummaryResponse[]
}