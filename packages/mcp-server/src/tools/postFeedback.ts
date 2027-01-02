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
  thread_id: z.number().int().min(1).optional(),
  event_type: z.enum(['comment', 'reply', 'resolve', 'reopen']).optional(),
  anchor_type: z.enum(['entry', 'file', 'text_line_range', 'image_rect']).optional(),
  file_path: z.string().min(1).optional(),
  anchor: z.record(z.unknown()).optional(),
  start_line: z.number().int().min(1).optional(),
  end_line: z.number().int().min(1).optional(),
  quote: z.string().optional(),
  image_rect: z.object({ x: z.number(), y: z.number(), w: z.number(), h: z.number() }).optional(),
  target_version: z.number().int().min(1).optional(),
  body: z.string().optional().default(''),
  referenced_version: z.number().int().min(1).optional(),
  attachment_ref: z.string().optional(),
  idempotency_key: z.string().min(1).max(128).optional(),
});

function formatFeedbackError(error: RecteonApiError): ToolResult {
  const bodyObj = (error.body && typeof error.body === 'object' ? error.body : {}) as Record<string, unknown>;
  const detailMsg =
    typeof bodyObj.message === 'string'
      ? bodyObj.message
      : (typeof bodyObj.detail === 'string' ? bodyObj.detail : error.message);

  if (error.status === 401) {
    const structured = {
      status: 401,
      error: error.errorCode ?? 'UNAUTHORIZED',
      message: detailMsg,
      recovery: 'Authentication failed. Check that a valid API Key or OAuth token with "comment" scope is configured.',
    };
    return {
      content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
      structuredContent: structured,
      isError: true,
    };
  }
  if (error.status === 403) {
    const structured = {
      status: 403,
      error: error.errorCode ?? 'MISSING_COMMENT_SCOPE',
      message: detailMsg,
      required_scope: 'comment',
      recovery: 'Credential lacks the "comment" scope required for post_feedback. Use a read+comment (or read+write) API key / OAuth grant.',
    };
    return {
      content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
      structuredContent: structured,
      isError: true,
    };
  }
  if (error.status === 409) {
    const structured = {
      status: 409,
      error: error.errorCode ?? 'CONFLICT',
      message: detailMsg,
      recovery:
        error.errorCode === 'IDEMPOTENCY_CONFLICT'
          ? 'This idempotency_key was already used with a different payload. Reuse the original payload or provide a new idempotency_key.'
          : 'Invalid thread state transition (e.g. resolving an already-resolved thread or reopening an already-open thread). Call list_threads to inspect current status.',
    };
    return {
      content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
      structuredContent: structured,
      isError: true,
    };
  }
  if (error.status === 422) {
    const structured = {
      status: 422,
      error: error.errorCode ?? 'VALIDATION_ERROR',
      message: detailMsg,
      recovery: 'Check anchor parameters (text_line_range 1-indexed bounds/quote, image_rect normalized xywh in [0,1]) and ensure attachment_ref uses http(s):// or a relative /path without unsafe URI schemes.',
    };
    return {
      content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
      structuredContent: structured,
      isError: true,
    };
  }
  return translateError(error, 'post feedback');
}

export const postFeedbackTool = (
  client: RecteonClient,
  config: Partial<Pick<ServerConfig, 'recteonUrl' | 'publicUrl'>>,
): ToolDefinition => {
  const refConfig: EntryRefConfig = {
    recteonUrl: config.recteonUrl ?? client.getBaseUrl(),
    publicUrl: config.publicUrl,
  };

  return {
    name: 'post_feedback',
    description:
      'Create a new anchored review thread (POST /api/v1/entries/{slug}/threads) or append a reply/resolve/reopen event ' +
      'to an existing thread (POST /api/v1/entries/{slug}/threads/{thread_id}/events). Requires "comment" scope.',
    annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
    securitySchemes: [{ type: 'oauth2', scopes: ['comment'] }],
    inputSchema: {
      type: 'object',
      properties: {
        slug: { type: 'string', description: 'Target entry slug (alias: ref, url).' },
        ref: { type: 'string', description: 'Entry slug or URL.' },
        url: { type: 'string', description: 'Entry URL.' },
        thread_id: {
          type: 'number',
          description: 'When provided, append a reply/resolve/reopen event to this existing thread.',
        },
        event_type: {
          type: 'string',
          enum: ['comment', 'reply', 'resolve', 'reopen'],
          description: 'Defaults to "comment" when creating a thread, or "reply" when thread_id is set.',
        },
        anchor_type: {
          type: 'string',
          enum: ['entry', 'file', 'text_line_range', 'image_rect'],
          description: 'Anchor granularity for a new thread (default: "entry").',
        },
        file_path: {
          type: 'string',
          description: 'Relative file path inside target_version (required for file, text_line_range, image_rect).',
        },
        anchor: {
          type: 'object',
          description: 'Anchor payload: { start_line, end_line, quote? } for text_line_range, or { x, y, w, h } normalized [0,1] for image_rect.',
        },
        start_line: { type: 'number', description: 'Shorthand 1-indexed start line for text_line_range (auto-infers anchor_type="text_line_range").' },
        end_line: { type: 'number', description: 'Shorthand 1-indexed end line for text_line_range (defaults to start_line).' },
        quote: { type: 'string', description: 'Optional line excerpt for text_line_range validation.' },
        image_rect: {
          type: 'object',
          description: 'Shorthand normalized [0,1] rect { x, y, w, h } for image_rect (auto-infers anchor_type="image_rect").',
          properties: { x: { type: 'number' }, y: { type: 'number' }, w: { type: 'number' }, h: { type: 'number' } },
          required: ['x', 'y', 'w', 'h'],
        },
        target_version: {
          type: 'number',
          description: 'Revision version to anchor the new thread to (defaults to current head_version).',
        },
        body: {
          type: 'string',
          description: 'Plain-text feedback body (required for comment/reply; optional for resolve/reopen).',
        },
        referenced_version: {
          type: 'number',
          description: 'Optional version referenced by this comment/event.',
        },
        attachment_ref: {
          type: 'string',
          description: 'Optional link-only attachment reference (https://, http://, or relative /path).',
        },
        idempotency_key: {
          type: 'string',
          description: 'Optional Idempotency-Key for safe retries.',
        },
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
        if (!resolvedSlug && entryRef.entryUid && entryRef.version !== undefined) {
          const pinned = await client.resolvePinnedRevision(entryRef.entryUid, entryRef.version, {
            userToken: ctx.userToken,
            mcpToolName: 'post_feedback',
          });
          resolvedSlug = pinned.slug;
        }
        if (!resolvedSlug) {
          throw new EntryRefError('Unable to resolve target entry slug from ref/url.');
        }

        const isFollowup =
          parsed.thread_id !== undefined ||
          (parsed.event_type !== undefined && parsed.event_type !== 'comment');

        if (isFollowup) {
          if (parsed.thread_id === undefined) {
            const structured = {
              status: 422,
              error: 'VALIDATION_ERROR',
              message: `thread_id is required when event_type is "${parsed.event_type}".`,
            };
            return {
              content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
              structuredContent: structured,
              isError: true,
            };
          }
          const evType = parsed.event_type && parsed.event_type !== 'comment' ? parsed.event_type : 'reply';
          const res = await client.createThreadEvent(
            resolvedSlug,
            parsed.thread_id,
            {
              event_type: evType,
              body: parsed.body,
              ...(parsed.referenced_version !== undefined ? { referenced_version: parsed.referenced_version } : {}),
              ...(parsed.attachment_ref !== undefined ? { attachment_ref: parsed.attachment_ref } : {}),
              ...(parsed.idempotency_key !== undefined ? { idempotency_key: parsed.idempotency_key } : {}),
            },
            parsed.idempotency_key ? { idempotency_key: parsed.idempotency_key } : undefined,
            ctx.userToken,
            'post_feedback',
          );
          const structured: Record<string, unknown> = {
            thread: res.thread,
            event: res.event,
            is_replayed: res.is_replayed,
          };
          return {
            content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
            structuredContent: structured,
          };
        }

        // Creating a new anchored thread (auto-infer anchor_type & normalize shorthand fields)
        const inferredAnchorType =
          parsed.anchor_type ??
          (parsed.image_rect !== undefined
            ? 'image_rect'
            : parsed.start_line !== undefined
              ? 'text_line_range'
              : parsed.file_path !== undefined
                ? 'file'
                : 'entry');
        const normalizedAnchor: Record<string, unknown> | undefined =
          parsed.anchor !== undefined
            ? parsed.anchor
            : inferredAnchorType === 'text_line_range' && parsed.start_line !== undefined
              ? {
                  start_line: parsed.start_line,
                  end_line: parsed.end_line ?? parsed.start_line,
                  ...(parsed.quote !== undefined ? { quote: parsed.quote } : {}),
                }
              : inferredAnchorType === 'image_rect' && parsed.image_rect !== undefined
                ? { ...parsed.image_rect }
                : undefined;

        const res = await client.createThread(
          resolvedSlug,
          {
            target_version: parsed.target_version ?? entryRef.version,
            anchor_type: inferredAnchorType,
            ...(parsed.file_path !== undefined ? { file_path: parsed.file_path } : {}),
            ...(normalizedAnchor !== undefined ? { anchor: normalizedAnchor } : {}),
            body: parsed.body,
            ...(parsed.referenced_version !== undefined ? { referenced_version: parsed.referenced_version } : {}),
            ...(parsed.attachment_ref !== undefined ? { attachment_ref: parsed.attachment_ref } : {}),
            ...(parsed.idempotency_key !== undefined ? { idempotency_key: parsed.idempotency_key } : {}),
          },
          parsed.idempotency_key ? { idempotency_key: parsed.idempotency_key } : undefined,
          ctx.userToken,
          'post_feedback',
        );
        const structured: Record<string, unknown> = {
          thread: res.thread,
          event: res.event,
          is_replayed: res.is_replayed,
        };
        return {
          content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
          structuredContent: structured,
        };
      } catch (error) {
        if (error instanceof RecteonApiError) {
          return formatFeedbackError(error);
        }
        if (error instanceof EntryRefError) {
          return {
            content: [{ type: 'text', text: error.message }],
            isError: true,
          };
        }
        return translateError(error, 'post feedback');
      }
    },
  };
};
