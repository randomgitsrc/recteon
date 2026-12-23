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

export interface CreateEntryRequest {
  slug?: string;
  summary: string;
  files: EntryFile[];
  tags?: string[];
  expires_in?: string;
  is_public?: boolean;
  idempotency_key?: string;
  team_id?: string;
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
}

export interface EntryResponse {
  id: number;
  slug: string;
  summary: string;
  tags: string[];
  files: EntryFileResponse[];
  created_at: string;
  expires_at: string | null;
  is_public: boolean;
}

export interface ListEntriesResponse {
  items: EntryResponse[];
  total: number;
  page: number;
  per_page: number;
}

export interface RawFileItem {
  id: number;
  filename: string;
  path: string | null;
  language: string | null;
  is_binary: boolean;
  size: number;
  content: string | null;
  content_encoding: string | null;
  file_url: string | null;
}

export interface EntryRawResponse {
  slug: string;
  summary: string;
  tags: string[];
  created_at: string;
  files: RawFileItem[];
  raw_url: string;
  team?: { slug: string; name: string } | null;
}

export interface SessionContext {
  userToken: string;
  userId: number;
  username: string;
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

export class RecteonApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(`Recteon API error ${status}: ${message}`);
    this.status = status;
  }
}
