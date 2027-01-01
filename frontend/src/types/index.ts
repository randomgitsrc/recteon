// Entry types
export interface ReadStats {
  totalCount: number
  uniqueReaders: number
  byChannel: Record<string, number>
  lastReadAt: string | null
}

export interface TeamRef {
  slug: string
  name: string
}

export interface Team {
  slug: string
  name: string
  memberCount: number
}

export interface TeamDetail extends Team {
  ownerUsername: string
  members: TeamMemberRef[]
}

export interface TeamMemberRef {
  id: number
  username: string
}

export interface TeamListResponse {
  owned: Team[]
  joined: Team[]
}

export interface CredentialActivityStats {
  created_7d: number
  created_30d: number
  updated_30d: number
  deleted_30d: number
  total_30d: number
}

export interface OriginActor {
  auth_type?: string | null
  credential_id?: number | null
  agent_key?: string | null
  display_label?: string | null
  client_type?: string | null
  user_id?: number | null
  username?: string | null
}

export interface OriginSummary {
  auth_type?: string | null
  credential_id?: number | null
  agent_key?: string | null
  display_label?: string | null
  client_type?: string | null
  updated_by_agent_key?: string | null
  updated_by_display_label?: string | null
}

export interface EntryOrigin {
  created_by?: OriginActor | null
  updated_by?: OriginActor | null
  declared_context?: Record<string, unknown> | null
}

export interface EntryAuditEvent {
  id: number
  entry_id?: number | null
  entry_slug?: string | null
  team_id?: number | null
  owner_user_id?: number | null
  action: string
  actor_user_id?: number | null
  actor_auth_type?: string | null
  actor_credential_id?: number | null
  actor_snapshot?: OriginActor | null
  mcp_tool_name?: string | null
  request_id?: string | null
  declared_session_ref?: string | null
  diff_summary?: Record<string, unknown> | null
  created_at?: string | null
}

export interface CredentialGovernancePatch {
  display_label?: string | null
  agent_key?: string | null
  client_type?: string | null
  notes?: string | null
  default_team_id?: number | string | null
  default_team_slug?: string | null
  default_visibility?: 'private' | 'team' | 'public' | null
  delete_policy?: 'any' | 'own_only' | 'disabled' | null
}

export interface Entry {
  id: number
  slug: string
  summary: string
  tags: string[]
  status: 'active' | 'archived'
  files: File[]
  fileCount?: number
  isPublic: boolean
  ownerId: number | null
  username: string | null
  expiresAt: string | null
  archivedAt: string | null
  createdAt: string
  updatedAt?: string
  teamId?: number | null
  team?: TeamRef | null
  teams?: TeamRef[]
  shareContext?: {
    isShareAccess: boolean
    sharedBy: string | null
  } | null
  revokedShares?: number | null
  readStats?: ReadStats | null
  starCount?: number
  isStarred?: boolean
  countdown?: CountdownInfo | null
  origin?: OriginSummary | EntryOrigin | null
  auditEvents?: EntryAuditEvent[]
  // G16 revision metadata
  entry_uid?: string | null
  head_version?: number
  resolved_version?: number | null
  is_historical?: boolean
  audience_generation?: number
  team_history_start_version?: number
  pinned_url?: string | null
}

// G16 Revision types
export interface RevisionMember {
  id: number
  path: string | null
  filename: string
  language: string | null
  is_binary: boolean
  is_primary?: boolean
  size: number
  line_count: number
  sha256?: string | null
}

export interface RevisionSummary {
  entry_uid: string | null
  slug: string
  version: number
  parent_version: number | null
  message: string | null
  change_summary: string | null
  author: string | null
  author_id: number | null
  created_at: string | null
  file_count: number
  total_size: number
  primary_file: string | null
  primary_path: string | null
  manifest_sha256: string | null
  restored_from_version: number | null
  pinned_url: string | null
}

export interface RevisionDetail extends RevisionSummary {
  head_version: number
  is_historical: boolean
  files: RevisionMember[]
}

export interface RevisionListResponse {
  entry_uid: string | null
  slug: string
  head_version: number
  audience_generation: number
  team_history_start_version: number
  visible_from_version: number
  access_role: string
  total: number
  limit: number
  offset: number
  items: RevisionSummary[]
}

export interface RevisionRenameItem {
  from: string
  to: string
}

export interface RevisionFileUpsertItem {
  path: string
  filename?: string
  content?: string
  content_base64?: string
  is_binary?: boolean
  is_primary?: boolean
  language?: string | null
  part?: string
  file?: globalThis.File
}

export interface CreateRevisionRequest {
  base_version?: number
  expected_version?: number
  entry_uid?: string | null
  audience_generation?: number
  message?: string
  change_summary?: string
  primary_path?: string | null
  primary_file?: string | null
  idempotency_key?: string
  restore_from_version?: number
  upsert_files?: RevisionFileUpsertItem[]
  renames?: RevisionRenameItem[]
  remove_paths?: string[]
  remove_file_ids?: number[]
}

export interface CreateRevisionResponse {
  entry_uid: string | null
  slug: string
  version: number
  parent_version: number | null
  head_version: number
  manifest_sha256: string | null
  primary_path: string | null
  status: string
  is_replayed: boolean
  restored_from_version: number | null
  pinned_url: string | null
  added?: unknown[]
  removed_paths?: string[]
  files: RevisionMember[]
}

// G16 Thread / Annotation types
export type ThreadAnchorType = 'entry' | 'file' | 'text_line_range' | 'image_rect'
export type ThreadStatus = 'open' | 'resolved'
export type ThreadEventType = 'comment' | 'reply' | 'resolve' | 'reopen'
export type ThreadAnchorState = 'unchanged' | 'modified' | 'deleted'

export interface ThreadEvent {
  id: number
  thread_id: number
  event_type: ThreadEventType
  body: string
  body_safe: string
  content_trust: 'untrusted_user_content'
  created_by: number | null
  author: string | null
  created_by_auth_type: string | null
  created_at: string | null
  referenced_version: number | null
  attachment_ref: string | null
  attachment_mode: 'link_only' | null
}

export interface EntryThread {
  id: number
  entry_id: number
  audience_generation: number
  target_version: number
  anchor_type: ThreadAnchorType
  file_path: string | null
  file_sha256: string | null
  anchor: Record<string, unknown>
  anchor_state: ThreadAnchorState
  status: ThreadStatus
  created_by: number | null
  author: string | null
  created_by_auth_type: string | null
  created_at: string | null
  updated_at: string | null
  resolved_at: string | null
  resolved_by: number | null
  resolved_by_author: string | null
  latest_event_id: number | null
  event_count: number
  events?: ThreadEvent[]
}

export interface ThreadListResponse {
  entry_uid: string | null
  slug: string
  head_version: number
  audience_generation: number
  cursor: string | null
  next_cursor: string
  has_more: boolean
  items: EntryThread[]
  events: ThreadEvent[]
}

export interface CreateThreadRequest {
  target_version?: number | null
  anchor_type?: ThreadAnchorType
  file_path?: string | null
  anchor?: Record<string, unknown> | null
  body: string
  referenced_version?: number | null
  attachment_ref?: string | null
  idempotency_key?: string | null
}

export interface CreateThreadEventRequest {
  event_type: Exclude<ThreadEventType, 'comment'> | ThreadEventType
  body?: string
  referenced_version?: number | null
  attachment_ref?: string | null
  idempotency_key?: string | null
}

export interface ThreadMutationResponse {
  thread: EntryThread
  event: ThreadEvent
  is_replayed: boolean
}

export interface CountdownInfo {
  status: 'paused' | 'running' | 'expired'
  remainingDays: number
  archiveDeleteAt: string | null
}

export interface File {
  id: number
  path: string | null
  filename: string
  language: string | null
  isBinary: boolean
  size: number
  lineCount: number
  is_primary?: boolean
  isPrimary?: boolean
}

// API response types
export interface EntryListResponse {
  items: Entry[]
  total: number
  page: number
  perPage: number
  ownerFound?: boolean | null
}

export type EntrySortOrder = 'relevance' | 'newest' | 'oldest'

export interface ListEntriesParams {
  q?: string
  tags?: string[]
  status?: string
  owner?: string
  starred?: boolean
  team?: string
  createdByAgent?: string
  clientType?: string
  authType?: string
  createdByCredentialId?: number
  sort?: EntrySortOrder
  page?: number
  perPage?: number
}

export interface OriginOptionItem {
  value: string
  count: number
}

export interface OriginFilterOptions {
  clients: OriginOptionItem[]
  agents: OriginOptionItem[]
  authTypes: OriginOptionItem[]
  unknownClientCount: number
}

// File tree types
export interface TreeNode {
  name: string
  fullPath: string
  isDir: boolean
  children: TreeNode[]
  file?: File
}

// TOC types
export interface TocHeading {
  level: number
  text: string
  id: string
}

// Markdown block types
export type MarkdownBlockType = "html" | "diagram"

export interface HtmlBlock {
  type: "html"
  html: string
}

export interface DiagramBlockData {
  type: "diagram"
  lang: "mermaid" | "plantuml" | "svg"
  code: string
  codeViewHtml: string
  index: number
}

export type MarkdownBlock = HtmlBlock | DiagramBlockData

export interface MarkdownBlocksResult {
  blocks: MarkdownBlock[]
  headings: TocHeading[]
}

// Publish (web publish entry) types
export interface PublishFileDraft {
  fileId: string
  file: globalThis.File
  filename: string
  size: number
  isBinary: boolean
  path: string
  encoded: string
}

export interface PublishLimits {
  defaultExpiresIn: string
  maxFileSize: number
  maxEntryFiles: number
  maxEntrySize: number
  maxSlugLength: number
  maxSummaryLength: number
  maxUserEntries?: number
  maxUserFiles?: number
  maxUserStorageBytes?: number
}

export interface UserQuota {
  usedEntries: number
  maxEntries: number
  usedFiles: number
  maxFiles: number
  usedStorageBytes: number
  maxStorageBytes: number
}

export interface PublishResult {
  slug: string
  expiresAt: string | null
  pageLink: string
  rawLink: string
  isPublic: boolean
}

// Theme
export type Theme = 'light' | 'dark'

// Auth types
export interface User {
  id: number
  username: string
  displayName: string | null
  isActive: boolean
  isAdmin: boolean
  createdAt: string
  disabledAt?: string | null
  disabledBy?: number | null
}

export interface AuthResponse {
  accessToken: string
  tokenType: string
  user: User
}

export interface UserListResponse {
  items: User[]
  total: number
  page: number
  perPage: number
}

export interface ListUsersParams {
  page?: number
  perPage?: number
  username?: string
}

export type AuthState = 'loading' | 'authenticated' | 'anonymous'

// API Key types
export interface ApiKey {
  id: number
  name: string
  keyPrefix: string
  expiresAt: string | null
  lastUsedAt: string | null
  lastToolName?: string | null
  createdAt: string
  displayLabel?: string | null
  agentKey?: string | null
  clientType?: string | null
  notes?: string | null
  defaultTeamId?: number | string | null
  defaultTeamSlug?: string | null
  defaultVisibility?: 'private' | 'team' | 'public' | null
  deletePolicy?: 'any' | 'own_only' | 'disabled' | null
  scopes?: string[] | null
  stats?: CredentialActivityStats
}

export interface ApiKeyCreateResult {
  id: number
  name: string
  key: string
  keyPrefix: string
  expiresAt: string | null
  createdAt: string
}

// Share types
export interface ShareInfo {
  id: number
  tokenPrefix: string
  expiresAt: string | null
  maxViews: number | null
  viewCount: number
  createdBy: number
  createdAt: string
  revokedAt: string | null
  pinned_version?: number | null
}

export interface ShareCreateResult {
  id: number
  tokenPrefix: string
  shareUrl: string
  expiresAt: string | null
  maxViews: number | null
  viewCount: number
  createdAt: string
  pinned_version?: number | null
}

// Star types
export type StarItem =
  | (Entry & { type: 'entry' })
  | {
      type: 'tombstone'
      id: number
      slug: string
      title: string
      deletedBy: string
      deletedAt: string
      reason: 'author_deleted' | 'expired'
    }

export interface StarListParams {
  filter?: string
  page?: number
  perPage?: number
}

export interface StarListResponse {
  items: StarItem[]
  total: number
}