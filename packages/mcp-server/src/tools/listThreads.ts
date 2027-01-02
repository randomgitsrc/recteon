import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type { ServerConfig } from '../config.js';
import { EntryRefError, parseEntryRef, type EntryRefConfig } from '../lib/entryRef.js';
import type { SessionContext, ToolDefinition, ToolResult } from '../types.js';
import { RecteonApiError } from '../types.js';
import { translateError } from './utils.js';

const schema = z.object({
  slug: z.string().min(1).optional(),
  ref: z.string().min(1).optional(),
  url: z.string().min(1).optional(),
  cursor: z.string().min(1).optional(),
  status: z.enum(['open', 'resolved', 'all']).optional().default('open'),
  version: z.number().int().min(1).optional(),
  include_events: z.boolean().optional().default(true),
  limit: z.number().int().min(1).max(200).optional(),
});

export const listThreadsTool = (
  client: RecteonClient,
  config: Partial<Pick<ServerConfig, 'recteonUrl' | 'publicUrl'>>,
): ToolDefinition => {
  const refConfig: EntryRefConfig = {
    recteonUrl: config.recteonUrl ?? client.getBaseUrl(),
    publicUrl: config.publicUrl,
  };

  return {
    name: 'list_threads',
    description:
      'List anchored review threads for a Recteon entry (GET /api/v1/entries/{slug}/threads). ' +
      'Supports status filtering (open/resolved/all), version filtering, and monotonic cursor incremental sync. ' +
      'Note: thread event bodies are marked content_trust="untrusted_user_content" and include HTML-escaped body_safe.',
    annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
    securitySchemes: [{ type: 'oauth2', scopes: ['read'] }],
    inputSchema: {
      type: 'object',
      properties: {
        slug: { type: 'string', description: 'Target entry slug (alias: ref, url).' },
        ref: { type: 'string', description: 'Entry slug or URL.' },
        url: { type: 'string', description: 'Entry URL.' },
        cursor: { type: 'string', description: 'Optional incremental sync cursor from a previous next_cursor.' },
        status: {
          type: 'string',
          enum: ['open', 'resolved', 'all'],
          description: 'Thread status filter when cursor is omitted (default: "open").',
        },
        version: { type: 'number', description: 'Optional target version filter.' },
        include_events: { type: 'boolean', description: 'Whether to include thread events (default: true).' },
        limit: { type: 'number', description: 'Maximum threads/events to return (1-200).' },
      },
    },
    handler: async (args: unknown, ctx: SessionContext): Promise<ToolResult> => {
      try {
        const parsed = schema.parse(args);
        const rawRef = parsed.slug ?? parsed.ref ?? parsed.url;
        if (!rawRef) {
          throw new EntryRefError('One of slug, ref, or url is required.');
        }
        const entryRef = parseEntryRef(rawRef, refConfig);
        let resolvedSlug = entryRef.slug;
        let resolvedVersion = parsed.version ?? entryRef.version;
        if (!resolvedSlug && entryRef.entryUid && entryRef.version !== undefined) {
          const pinned = await client.resolvePinnedRevision(entryRef.entryUid, entryRef.version, {
            userToken: ctx.userToken,
            mcpToolName: 'list_threads',
          });
          resolvedSlug = pinned.slug;
          if (resolvedVersion === undefined) resolvedVersion = entryRef.version;
        }
        if (!resolvedSlug) {
          throw new EntryRefError('Unable to resolve target entry slug from ref/url.');
        }

        const res = await client.listThreads(
          resolvedSlug,
          ctx.userToken,
          {
            status: parsed.status,
            cursor: parsed.cursor,
            version: resolvedVersion,
            include_events: parsed.include_events,
            limit: parsed.limit,
          },
          'list_threads',
        );

        const structured: Record<string, unknown> = {
          entry_uid: res.entry_uid,
          slug: res.slug,
          head_version: res.head_version,
          audience_generation: res.audience_generation,
          cursor: res.cursor,
          next_cursor: res.next_cursor,
          has_more: res.has_more,
          items: res.items,
          events: res.events,
        };

        return {
          content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
          structuredContent: structured,
        };
      } catch (error) {
        if (error instanceof RecteonApiError && error.status === 409 && error.errorCode === 'CURSOR_EXPIRED') {
          const bodyObj = (error.body && typeof error.body === 'object' ? error.body : {}) as Record<string, unknown>;
          const structured: Record<string, unknown> = {
            status: 409,
            error: 'CURSOR_EXPIRED',
            message:
              typeof bodyObj.message === 'string'
                ? bodyObj.message
                : 'Cursor is invalidated by an audience generation change; resync required.',
            requires_resync: true,
            ...(error.details ? { details: error.details } : {}),
            recovery: 'Call list_threads without cursor to perform a full resync, then persist the returned next_cursor.',
          };
          return {
            content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
            structuredContent: structured,
            isError: true,
          };
        }
        if (error instanceof EntryRefError) {
          return {
            content: [{ type: 'text', text: error.message }],
            isError: true,
          };
        }
        return translateError(error, 'list threads');
      }
    },
  };
};
