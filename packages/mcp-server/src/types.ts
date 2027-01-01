/**
 * Recteon MCP Server Type Definitions
 */

import type { StreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/streamableHttp.js';
import type { Server } from '@modelcontextprotocol/sdk/server/index.js';
import type { CallToolResult } from '@modelcontextprotocol/sdk/types.js';
import type { MergedConfig } from './config/merge.js';

export type { MergedConfig as ServerConfig } from './config/merge.js';

export interface EntryFile {
  filename: string;
  content?: string;
  content_base64?: string;
  path?: string;
}

export interface CredentialInfo {
  id?: number | null;
  auth_type?: string | null;
  agent_key?: string | null;
  display_label?: string | null;
  client_type?: string | null;
  default_team_id?: number | string | null;
  default_team_slug?: string | null;
  default_visibility?: string | null;
  delete_policy?: string | null;
  scopes?: string[];
}

export interface OriginActor {
  auth_type?: string | null;
  credential_id?: number | null;
  agent_key?: string | null;
  display_label?: string | null;
  client_type?: string | null;
  user_id?: number | null;
  username?: string | null;
  [key: string]: unknown;
}

export interface OriginSummary {
  auth_type?: string | null;
  credential_id?: number | null;
  agent_key?: string | null;
  display_label?: string | null;
  client_type?: string | null;
  updated_by_agent_key?: string | null;
  updated_by_display_label?: string | null;
}

export interface EntryOrigin {
  created_by?: OriginActor | null;
  updated_by?: OriginActor | null;
  declared_context?: Record<string, unknown> | null;
}

export interface EntryAuditEvent {
  id: number;
  entry_id?: number | null;
  entry_slug?: string | null;
  team_id?: number | null;
  owner_user_id?: number | null;
  action: string;
  actor_user_id?: number | null;
  actor_auth_type?: string | null;
  actor_credential_id?: number | null;
  actor_snapshot?: OriginActor | null;
  mcp_tool_name?: string | null;
  request_id?: string | null;
  declared_session_ref?: string | null;
  diff_summary?: Record<string, unknown> | null;
  created_at?: string | null;
}

export interface ListAuditEventsResponse {
  items: EntryAuditEvent[];
  total: number;
  limit: number;
  offset: number;
}

export interface TeamRef {
  slug: string;
  name: string;
}

export type EntrySortOrder = 'relevance' | 'newest' | 'oldest';

export interface ListEntriesOriginFilters {
  created_by_agent?: string;
  client_type?: string;
  auth_type?: string;
  created_by_auth_type?: string;
  created_by_credential_id?: number;
  team?: string;
  sort?: EntrySortOrder;
}

export interface ListAuditEventsParams {
  entry_slug?: string;
  agent_key?: string;
  action?: string;
  limit?: number;
  offset?: number;
}

export interface CopyFilesFromSpec {
  source_slug: string;
  files?: string[];
}

export interface UploadSessionCreatedResponse {
  session_id: number;
  entry_slug: string;
  token_prefix: string;
  upload_token: string;
  api_upload_url: string;
  complete_url: string;
  status: string;
  max_requests: number;
  request_count: number;
  created_at: string;
  expires_at: string;
  max_file_size_bytes?: number | null;
  max_entry_size_bytes?: number | null;
  current_entry_size_bytes?: number | null;
  remaining_entry_size_bytes?: number | null;
}

export interface DownloadSessionCreatedResponse {
  session_id: number;
  entry_slug: string;
  token_prefix: string;
  download_token: string;
  file_download_url_template: string;
  archive_download_url: string;
  status: string;
  max_requests: number;
  request_count: number;
  created_at: string;
  expires_at: string;
}

export interface CreateEntryRequest {
  slug?: string;
  summary: string;
  files?: EntryFile[];
  copy_files_from?: CopyFilesFromSpec;
  tags?: string[];
  expires_in?: string;
  is_public?: boolean;
  idempotency_key?: string;
  team_id?: string;
  team_ids?: string[];
  client_ref?: string;
  request_upload_session?: boolean;
  upload_session_ttl_seconds?: number;
  upload_session_max_requests?: number;
}

export interface Team {
  slug: string;
  name: string;
  member_count: number;
}

export interface TeamListResponse {
  owned: Team[];
  joined: Team[];
}

export interface EntryFileResponse {
  id: number;
  filename: string;
  path: string | null;
  language: string;
  size: number;
  is_primary?: boolean;
  sha256?: string | null;
}

export interface CreateEntryResponse {
  id: number;
  slug: string;
  url?: string;
  summary?: string;
  tags?: string[];
  files: EntryFileResponse[];
  owner_id?: number | null;
  created_at: string;
  expires_at: string | null;
  is_public: boolean;
  team_id?: number | null;
  team?: TeamRef | null;
  teams?: TeamRef[];
  origin?: EntryOrigin | null;
  upload_session?: UploadSessionCreatedResponse | null;
  upload_session_error?: string | null;
}

export interface EntryResponse {
  id: number;
  slug: string;
  summary: string;
  tags: string[];
  status?: string;
  files: EntryFileResponse[];
  created_at: string;
  updated_at?: string;
  expires_at: string | null;
  is_public: boolean;
  team_id?: number | null;
  team?: TeamRef | null;
  teams?: TeamRef[];
  origin?: OriginSummary | EntryOrigin | null;
  audit_events?: EntryAuditEvent[];
  added_file_count?: number | null;
  added_files?: string[] | null;
  entry_uid?: string | null;
  head_version?: number;
  resolved_version?: number | null;
  is_historical?: boolean;
  audience_generation?: number;
  team_history_start_version?: number;
  pinned_url?: string | null;
}

export interface EntryListItemResponse {
  id: number;
  slug: string;
  summary: string;
  tags: string[];
  status?: string;
  file_count: number;
  is_public: boolean;
  owner_id?: number | null;
  username?: string | null;
  team_id?: number | null;
  team?: TeamRef | null;
  teams?: TeamRef[];
  expires_at: string | null;
  archived_at?: string | null;
  created_at: string;
  updated_at?: string;
  star_count?: number;
  is_starred?: boolean;
  origin?: OriginSummary | null;
}

export interface ListEntriesResponse {
  items: EntryListItemResponse[];
  total: number;
  page: number;
  per_page: number;
  owner_found?: boolean | null;
}

export interface RawFileItem {
  id: number;
  filename: string;
  path: string | null;
  language: string | null;
  is_binary: boolean;
  is_primary?: boolean;
  size: number;
  line_count?: number | null;
  content: string | null;
  content_encoding: string | null;
  file_url: string | null;
  sha256?: string | null;
}

export interface EntryRawResponse {
  slug: string;
  summary: string;
  tags: string[];
  created_at: string;
  is_public?: boolean;
  primary_file?: string | null;
  origin?: EntryOrigin | OriginSummary | null;
  file_count?: number;
  total_size_bytes?: number;
  files: RawFileItem[];
  raw_url: string;
  team?: TeamRef | null;
  teams?: TeamRef[];
  entry_uid?: string | null;
  head_version?: number;
  resolved_version?: number | null;
  is_historical?: boolean;
  audience_generation?: number;
  team_history_start_version?: number;
  pinned_url?: string | null;
}

export interface SessionContext {
  userToken: string;
  userId: number;
  username: string;
  credential?: CredentialInfo | null;
  namespace?: string;
  pathNamespaces?: Record<string, Record<string, string>>;
}


export interface ToolCallExtra {
  _meta?: {
    progressToken?: string | number;
    [key: string]: unknown;
  };
  sendNotification?: (notification: {
    method: 'notifications/progress';
    params: {
      progressToken: string | number;
      progress: number;
      total?: number;
      message?: string;
    };
  }) => Promise<void> | void;
}

export type ToolHandler = (
  args: unknown,
  context: SessionContext,
  extra?: ToolCallExtra,
) => Promise<ToolResult>;

export interface ToolAnnotations {
  readOnlyHint?: boolean;
  destructiveHint?: boolean;
  idempotentHint?: boolean;
  openWorldHint?: boolean;
}

export type ToolSecurityScheme =
  | { type: 'noauth' }
  | { type: 'oauth2'; scopes: string[] };

export interface ToolDefinition {
  name: string;
  description: string;
  inputSchema: object;
  outputSchema?: object;
  annotations?: ToolAnnotations;
  securitySchemes?: ToolSecurityScheme[];
  _meta?: Record<string, unknown>;
  handler: ToolHandler;
}

export interface ToolResult {
  content: Array<{
    type: 'text' | 'image' | 'resource';
    text?: string;
    mimeType?: string;
    data?: string;
  }>;
  structuredContent?: Record<string, unknown>;
  _meta?: Record<string, unknown>;
  isError?: boolean;
}

export function toSDKResult(result: ToolResult): CallToolResult {
  return result as CallToolResult;
}

export interface RevisionSummary {
  entry_uid: string | null;
  slug: string;
  version: number;
  parent_version: number | null;
  message?: string | null;
  change_summary?: string | null;
  author?: string | null;
  author_id?: number | null;
  created_at?: string | null;
  file_count: number;
  total_size: number;
  primary_file?: string | null;
  primary_path?: string | null;
  manifest_sha256?: string | null;
  restored_from_version?: number | null;
  pinned_url?: string | null;
}

export interface ListRevisionsResponse {
  entry_uid: string | null;
  slug: string;
  head_version: number;
  audience_generation: number;
  team_history_start_version: number;
  visible_from_version: number;
  access_role?: string;
  total: number;
  limit: number;
  offset: number;
  items: RevisionSummary[];
}

export interface RevisionUpsertFile {
  path: string;
  filename?: string;
  content?: string;
  content_base64?: string;
  is_binary?: boolean;
  is_primary?: boolean;
  language?: string | null;
  part?: string;
}

export interface RevisionRename {
  from: string;
  to: string;
}

export interface CreateRevisionRequest {
  base_version?: number;
  expected_version?: number;
  entry_uid?: string;
  audience_generation?: number;
  idempotency_key?: string;
  message?: string;
  change_summary?: string;
  primary_path?: string;
  primary_file?: string;
  upsert_files?: RevisionUpsertFile[];
  renames?: RevisionRename[];
  remove_paths?: string[];
  remove_file_ids?: number[];
  restore_from_version?: number;
}

export interface CreateRevisionResponse {
  entry_uid: string | null;
  slug: string;
  version: number;
  parent_version: number | null;
  head_version: number;
  manifest_sha256: string | null;
  primary_path: string | null;
  status: 'committed' | 'unchanged' | string;
  is_replayed?: boolean;
  restored_from_version?: number | null;
  pinned_url?: string | null;
  added?: Array<Record<string, unknown>>;
  removed_paths?: string[];
  files: Array<{
    id: number;
    path: string | null;
    filename: string;
    language: string | null;
    is_binary: boolean;
    is_primary: boolean;
    size: number;
    line_count: number | null;
    sha256: string | null;
  }>;
}

export interface UpdateEntryMetadataRequest {
  summary?: string;
  tags?: string[];
  expires_in?: string;
  status?: string;
}

export type ThreadAnchorType = 'entry' | 'file' | 'text_line_range' | 'image_rect';
export type ThreadStatus = 'open' | 'resolved';
export type ThreadStatusFilter = 'open' | 'resolved' | 'all';
export type ThreadEventType = 'comment' | 'reply' | 'resolve' | 'reopen';
export type ThreadAnchorState = 'unchanged' | 'modified' | 'deleted';

export interface ThreadEventRecord {
  id: number;
  thread_id: number;
  event_type: ThreadEventType;
  body: string;
  body_safe: string;
  content_trust: string;
  created_by: number | null;
  author: string | null;
  created_by_auth_type: string | null;
  created_at: string | null;
  referenced_version: number | null;
  attachment_ref: string | null;
  attachment_mode: string | null;
}

export interface ReviewThread {
  id: number;
  entry_id: number;
  audience_generation: number;
  target_version: number;
  anchor_type: ThreadAnchorType;
  file_path: string | null;
  file_sha256: string | null;
  anchor: Record<string, unknown>;
  anchor_state: ThreadAnchorState;
  status: ThreadStatus;
  created_by: number | null;
  author: string | null;
  created_by_auth_type: string | null;
  created_at: string | null;
  updated_at: string | null;
  resolved_at: string | null;
  resolved_by: number | null;
  resolved_by_author: string | null;
  latest_event_id: number | null;
  event_count: number;
  events?: ThreadEventRecord[];
}

export interface ListThreadsParams {
  status?: ThreadStatusFilter;
  cursor?: string;
  version?: number;
  include_events?: boolean;
  limit?: number;
}

export interface ListThreadsResponse {
  entry_uid: string | null;
  slug: string;
  head_version: number;
  audience_generation: number;
  cursor: string | null;
  next_cursor: string;
  has_more: boolean;
  items: ReviewThread[];
  events: ThreadEventRecord[];
}

export interface CreateThreadRequest {
  target_version?: number;
  anchor_type?: ThreadAnchorType;
  file_path?: string;
  anchor?: Record<string, unknown>;
  body: string;
  referenced_version?: number;
  attachment_ref?: string;
  idempotency_key?: string;
}

export interface CreateThreadEventRequest {
  event_type: Exclude<ThreadEventType, 'comment'>;
  body?: string;
  referenced_version?: number;
  attachment_ref?: string;
  idempotency_key?: string;
}

export interface ThreadMutationResponse {
  thread: ReviewThread;
  event: ThreadEventRecord;
  is_replayed: boolean;
}

export class RecteonApiError extends Error {
  status: number;
  errorCode?: string;
  details?: Record<string, unknown>;
  body?: unknown;

  constructor(
    status: number,
    message: string,
    extra?: { errorCode?: string; details?: Record<string, unknown>; body?: unknown },
  ) {
    super(`Recteon API error ${status}: ${message}`);
    this.status = status;
    if (extra?.errorCode !== undefined) this.errorCode = extra.errorCode;
    if (extra?.details !== undefined) this.details = extra.details;
    if (extra?.body !== undefined) this.body = extra.body;
  }
}
