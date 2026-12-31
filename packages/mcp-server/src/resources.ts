/**
 * Recteon MCP resources (T015).
 *
 * Entries are exposed as `recteon://entry/{slug}` resources so MCP clients can
 * browse published artifacts through the resource primitive instead of pulling
 * them through tool calls. Markdown entries read back as `text/markdown`; any
 * other entry reads back as a structured JSON document listing every file.
 */
import type { Server } from '@modelcontextprotocol/sdk/server/index.js';
import {
  ListResourcesRequestSchema,
  McpError,
  ReadResourceRequestSchema,
  ErrorCode,
} from '@modelcontextprotocol/sdk/types.js';
import type { RecteonClient } from './client.js';
// contract: G11-C6 — rely solely on backend ?purify=true (duplicate client purify.ts removed)
import type { EntryRawResponse, RawFileItem, SessionContext, ToolDefinition } from './types.js';
import { RecteonApiError } from './types.js';

export const ENTRY_RESOURCE_PREFIX = 'recteon://entry/';

const LIST_PAGE_SIZE = 100;
const LIST_MAX_ENTRIES = 200;

export function entryResourceUri(slug: string): string {
  return `${ENTRY_RESOURCE_PREFIX}${slug}`;
}

export function parseEntryResourceUri(uri: string): string | null {
  if (!uri.startsWith(ENTRY_RESOURCE_PREFIX)) return null;
  const slug = uri.slice(ENTRY_RESOURCE_PREFIX.length);
  if (!slug || slug.includes('/') || slug.includes('?') || slug.includes('#')) return null;
  return slug;
}

function isMarkdown(file: RawFileItem): boolean {
  return !file.is_binary && file.language === 'markdown' && file.content !== null;
}

export function selectMarkdownFile(files: RawFileItem[]): RawFileItem | null {
  const markdown = files.filter(isMarkdown);
  if (markdown.length === 0) return null;
  for (const wanted of ['readme.md', 'index.md']) {
    const hit = markdown.find((f) => !f.path && f.filename.toLowerCase() === wanted);
    if (hit) return hit;
  }
  return markdown[0];
}

function serializeEntry(raw: EntryRawResponse): string {
  return JSON.stringify(
    {
      slug: raw.slug,
      summary: raw.summary,
      tags: raw.tags,
      created_at: raw.created_at,
      team: raw.team ?? (raw.teams?.[0] ?? null),
      teams: raw.teams ?? (raw.team ? [raw.team] : []),
      files: raw.files.map((f) => ({
        filename: f.filename,
        path: f.path,
        language: f.language,
        is_binary: f.is_binary,
        size: f.size,
        sha256: f.sha256 ?? null,
        content: f.content,
        file_url: f.file_url,
      })),
    },
    null,
    2,
  );
}

async function listVisibleEntries(client: RecteonClient, ctx: SessionContext) {
  const resources: Array<Record<string, unknown>> = [];
  for (let page = 1; resources.length < LIST_MAX_ENTRIES; page += 1) {
    const result = await client.listEntries(ctx.userToken, page, LIST_PAGE_SIZE);
    for (const entry of result.items ?? []) {
      resources.push({
        uri: entryResourceUri(entry.slug),
        name: `${entry.slug} — ${entry.summary}`,
        title: entry.summary || entry.slug,
        mimeType: 'text/markdown',
        annotations: { audience: ['user', 'assistant'], priority: 0.5 },
      });
      if (resources.length >= LIST_MAX_ENTRIES) break;
    }
    if (!result.items || result.items.length < LIST_PAGE_SIZE) break;
  }
  return resources;
}

async function readEntryResource(
  client: RecteonClient,
  ctx: SessionContext,
  uri: string,
): Promise<{ uri: string; mimeType: string; text: string }> {
  const slug = parseEntryResourceUri(uri);
  if (!slug) {
    throw new McpError(
      ErrorCode.InvalidParams,
      `无法识别的资源 URI：${uri}（期望 ${ENTRY_RESOURCE_PREFIX}{slug}）`,
    );
  }

  let raw: EntryRawResponse;
  try {
    raw = await client.fetchEntryRawAuthenticated(slug, ctx.userToken);
  } catch (error) {
    if (error instanceof RecteonApiError && error.status === 404) {
      throw new McpError(
        ErrorCode.InternalError,
        `无法读取资源 ${uri}：该 entry 为私有（需要分享链接）或 slug 不存在`,
        { uri },
      );
    }
    throw error;
  }

  const markdown = selectMarkdownFile(raw.files ?? []);
  if (markdown && markdown.content !== null) {
    return { uri, mimeType: 'text/markdown', text: markdown.content };
  }
  return { uri, mimeType: 'application/json', text: serializeEntry(raw) };
}

export function registerEntryResources(
  server: Server,
  client: RecteonClient,
  context: () => SessionContext | undefined,
): void {
  server.setRequestHandler(ListResourcesRequestSchema, async () => {
    const ctx = context();
    if (!ctx) {
      throw new McpError(ErrorCode.InternalError, 'No session context');
    }
    return { resources: await listVisibleEntries(client, ctx) };
  });

  server.setRequestHandler(ReadResourceRequestSchema, async (request) => {
    const ctx = context();
    if (!ctx) {
      throw new McpError(ErrorCode.InternalError, 'No session context');
    }
    const resource = await readEntryResource(client, ctx, request.params.uri);
    return { contents: [resource] };
  });
}

export type ResourceToolDefinition = ToolDefinition;
