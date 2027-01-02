import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type { ServerConfig } from '../config.js';
import { EntryRefError, parseEntryRef, type EntryRefConfig } from '../lib/entryRef.js';
import { collectLocalFiles } from '../lib/localFiles.js';
import type {
  CreateRevisionRequest,
  CreateRevisionResponse,
  RevisionUpsertFile,
  SessionContext,
  ToolDefinition,
  ToolResult,
  UpdateEntryMetadataRequest,
} from '../types.js';
import { RecteonApiError } from '../types.js';
import { translateError } from './utils.js';

const upsertSchema = z.object({
  path: z.string().min(1).optional(),
  filename: z.string().min(1).optional(),
  content: z.string().optional(),
  content_base64: z.string().optional(),
  local_path: z.string().min(1).optional(),
  is_binary: z.boolean().optional(),
  is_primary: z.boolean().optional(),
  language: z.string().nullable().optional(),
});

const renameSchema = z.object({
  from: z.string().min(1),
  to: z.string().min(1),
});

const metadataSchema = z.object({
  summary: z.string().optional(),
  tags: z.array(z.string()).optional(),
  expires_in: z.string().optional(),
});

const baseSchema = z.object({
  entry_id: z.string().min(1).optional(),
  slug: z.string().min(1).optional(),
  url: z.string().min(1).optional(),
  ref: z.string().min(1).optional(),
  base_version: z.number().int().min(0).optional(),
  expected_version: z.number().int().min(0).optional(),
  entry_uid: z.string().min(1).optional(),
  audience_generation: z.number().int().min(1).optional(),
  if_match: z.string().min(1).optional(),
  idempotency_key: z.string().min(1).max(128).optional(),
  message: z.string().optional(),
  change_summary: z.string().optional(),
  upserts: z.array(upsertSchema).optional(),
  files: z.array(upsertSchema).optional(),
  renames: z.array(renameSchema).optional(),
  remove_paths: z.array(z.string().min(1)).optional(),
  primary_file: z.string().min(1).optional(),
  primary_path: z.string().min(1).optional(),
  restore_from_version: z.number().int().min(1).optional(),
  summary: z.string().optional(),
  tags: z.array(z.string()).optional(),
  expires_in: z.string().optional(),
  metadata: metadataSchema.optional(),
});

function resolveTargetSlug(
  input: { entry_id?: string; slug?: string; url?: string; ref?: string },
  refConfig: EntryRefConfig,
): string {
  const raw = input.slug ?? input.url ?? input.ref ?? input.entry_id;
  if (!raw || !raw.trim()) {
    throw new EntryRefError('One of slug, url, ref, or entry_id is required.');
  }
  const parsed = parseEntryRef(raw, refConfig);
  if (!parsed.slug) {
    throw new EntryRefError(
      'Pinned revision URL (/r/{entry_uid}/{n}) cannot be updated directly; pass the entry slug or page URL.',
    );
  }
  return parsed.slug;
}

function buildConflictErrorResult(
  status: number,
  errorCode: string | undefined,
  message: string,
  currentVersion: unknown,
  details?: Record<string, unknown>,
): ToolResult {
  let recovery: string;
  if (status === 428) {
    recovery = 'Missing required baseline version. Call get_entry(ref=slug) to read the current head_version, then retry update_entry with base_version=<head_version> (or if_match="v<head_version>").';
  } else if (status === 412) {
    recovery = 'If-Match precondition failed. Call get_entry(ref=slug) to fetch the latest version, reconcile changes, and retry with the updated base_version / If-Match ETag.';
  } else if (errorCode === 'IDEMPOTENCY_CONFLICT') {
    recovery = 'This idempotency_key was already used with a different payload. Either replay the exact original payload or generate a fresh idempotency_key.';
  } else {
    recovery = currentVersion !== undefined
      ? `Version conflict (current_version=${String(currentVersion)}). Call get_entry(ref=slug) to inspect v${String(currentVersion)}, merge your edits, and retry with base_version=${String(currentVersion)}.`
      : 'Version conflict. Call get_entry(ref=slug) to inspect the latest head_version, merge your edits, and retry.';
  }

  const structured: Record<string, unknown> = {
    status,
    error: errorCode ?? (status === 428 ? 'PRECONDITION_REQUIRED' : status === 412 ? 'PRECONDITION_FAILED' : 'VERSION_CONFLICT'),
    message,
    ...(currentVersion !== undefined ? { current_version: currentVersion } : {}),
    recovery,
    ...(details ? { details } : {}),
  };

  return {
    content: [{
      type: 'text',
      text: JSON.stringify(structured, null, 2),
    }],
    structuredContent: structured,
    isError: true,
  };
}

export const updateEntryTool = (client: RecteonClient, config: ServerConfig): ToolDefinition => {
  const isLocal = config.mode === 'local';
  const refConfig: EntryRefConfig = {
    recteonUrl: config.recteonUrl,
    publicUrl: config.publicUrl,
  };

  const upsertProperties: Record<string, unknown> = {
    path: { type: 'string', description: 'Target relative file path inside the entry (e.g. "docs/plan.md").' },
    filename: { type: 'string', description: 'Fallback filename if path is omitted.' },
    content: { type: 'string', description: 'Inline UTF-8 text content.' },
    content_base64: { type: 'string', description: 'Inline base64-encoded binary content.' },
    is_binary: { type: 'boolean', description: 'Optional binary hint.' },
    is_primary: { type: 'boolean', description: 'Mark this file as the primary preview file.' },
    language: { type: 'string', description: 'Optional language hint.' },
  };
  if (isLocal) {
    upsertProperties.local_path = {
      type: 'string',
      description: 'Local filesystem path to read and upload (local mode only; restricted by allowed_paths).',
    };
  }

  return {
    name: 'update_entry',
    description:
      'Publish a new atomic revision of an existing Recteon entry via POST /api/v1/entries/{slug}/revisions. ' +
      'Requires base_version (or if_match) for optimistic concurrency control and surfaces structured 428/409/412 conflict errors with current_version and recovery steps.' +
      (isLocal
        ? ' Local mode supports inline content and local_path file uploads.'
        : ' Remote mode accepts inline UTF-8/base64 content only (local filesystem paths are rejected).'),
    annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
    securitySchemes: [{ type: 'oauth2', scopes: ['write'] }],
    inputSchema: {
      type: 'object',
      properties: {
        slug: { type: 'string', description: 'Target entry slug (alias: entry_id, url, ref).' },
        entry_id: { type: 'string', description: 'Alias for slug.' },
        url: { type: 'string', description: 'Entry URL to resolve slug from.' },
        ref: { type: 'string', description: 'Alias for slug or entry URL.' },
        base_version: {
          type: 'number',
          description: 'Required baseline version for optimistic concurrency control (head_version read from get_entry).',
        },
        if_match: {
          type: 'string',
          description: 'Optional HTTP If-Match ETag header (e.g. "\\"v2\\"").',
        },
        idempotency_key: {
          type: 'string',
          description: 'Optional Idempotency-Key for safe retries.',
        },
        message: {
          type: 'string',
          description: 'Human-readable revision change summary (alias: change_summary).',
        },
        files: {
          type: 'array',
          description: 'Alias for upserts (matches create_entry). Files to add or replace in this revision.',
          items: { type: 'object', properties: upsertProperties },
        },
        upserts: {
          type: 'array',
          description: isLocal
            ? 'Files to add or replace (inline content/content_base64 or local_path in local mode).'
            : 'Files to add or replace (inline content/content_base64 only; local_path is forbidden in remote mode).',
          items: {
            type: 'object',
            properties: upsertProperties,
          },
        },
        renames: {
          type: 'array',
          description: 'Existing files to rename inside the entry.',
          items: {
            type: 'object',
            properties: {
              from: { type: 'string' },
              to: { type: 'string' },
            },
            required: ['from', 'to'],
          },
        },
        remove_paths: {
          type: 'array',
          description: 'Relative paths of existing files to remove in this revision.',
          items: { type: 'string' },
        },
        primary_file: {
          type: 'string',
          description: 'Optional primary preview file path for this revision (alias: primary_path).',
        },
        restore_from_version: {
          type: 'number',
          description: 'Restore an earlier version as a new forward revision (mutually exclusive with upserts/renames/remove_paths).',
        },
        summary: { type: 'string', description: 'Optional metadata update: entry summary (applied via PATCH without bumping content version).' },
        tags: { type: 'array', items: { type: 'string' }, description: 'Optional metadata update: entry tags.' },
        expires_in: { type: 'string', description: 'Optional metadata update: expiration duration.' },
        metadata: {
          type: 'object',
          description: 'Optional metadata update object ({ summary, tags, expires_in }).',
          properties: {
            summary: { type: 'string' },
            tags: { type: 'array', items: { type: 'string' } },
            expires_in: { type: 'string' },
          },
        },
      },
    },
    handler: async (args: unknown, ctx: SessionContext): Promise<ToolResult> => {
      try {
        const parsed = baseSchema.parse(args);
        const slug = resolveTargetSlug(parsed, refConfig);
        const baseVersion = parsed.base_version ?? parsed.expected_version;

        const upserts = [...(parsed.upserts ?? []), ...(parsed.files ?? [])];
        const renames = parsed.renames ?? [];
        const removePaths = parsed.remove_paths ?? [];
        const message = parsed.message ?? parsed.change_summary;
        const primaryPath = parsed.primary_path ?? parsed.primary_file;

        const metadataUpdate: UpdateEntryMetadataRequest = {};
        if (parsed.metadata?.summary !== undefined || parsed.summary !== undefined) {
          metadataUpdate.summary = parsed.summary ?? parsed.metadata?.summary;
        }
        if (parsed.metadata?.tags !== undefined || parsed.tags !== undefined) {
          metadataUpdate.tags = parsed.tags ?? parsed.metadata?.tags;
        }
        if (parsed.metadata?.expires_in !== undefined || parsed.expires_in !== undefined) {
          metadataUpdate.expires_in = parsed.expires_in ?? parsed.metadata?.expires_in;
        }
        const hasMetadataUpdate = Object.keys(metadataUpdate).length > 0;
        const hasContentUpdate =
          parsed.restore_from_version !== undefined ||
          upserts.length > 0 ||
          renames.length > 0 ||
          removePaths.length > 0 ||
          primaryPath !== undefined;

        // Remote-mode safety boundary: never read local filesystem paths in remote mode!
        if (!isLocal && upserts.some((u) => u.local_path !== undefined)) {
          const structured = {
            status: 400,
            error: 'REMOTE_LOCAL_PATH_FORBIDDEN',
            message: 'local_path is not allowed in remote mode. Provide inline UTF-8 content or content_base64 instead.',
          };
          return {
            content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
            structuredContent: structured,
            isError: true,
          };
        }

        if (
          parsed.restore_from_version !== undefined &&
          (upserts.length > 0 || renames.length > 0 || removePaths.length > 0)
        ) {
          const structured = {
            status: 422,
            error: 'INVALID_PARAMETERS',
            message: 'restore_from_version cannot be combined with upserts, renames, or remove_paths.',
          };
          return {
            content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
            structuredContent: structured,
            isError: true,
          };
        }

        // Enforce required baseline version before hitting backend when doing a content revision.
        if (hasContentUpdate && baseVersion === undefined && !parsed.if_match) {
          return buildConflictErrorResult(
            428,
            'PRECONDITION_REQUIRED',
            'base_version (or if_match) is required to publish a revision safely.',
            undefined,
          );
        }

        if (!hasContentUpdate && !hasMetadataUpdate) {
          const structured = {
            status: 422,
            error: 'INVALID_PARAMETERS',
            message: 'Provide at least one revision change (upserts, renames, remove_paths, primary_file, restore_from_version) or metadata update (summary, tags, expires_in).',
          };
          return {
            content: [{ type: 'text', text: JSON.stringify(structured, null, 2) }],
            structuredContent: structured,
            isError: true,
          };
        }

        let revisionResult: CreateRevisionResponse | undefined;
        if (hasContentUpdate) {
          const inlineUpserts: RevisionUpsertFile[] = [];
          const multipartFiles: Array<{ part: string; filename: string; path: string; content: Buffer }> = [];

          for (const item of upserts) {
            const targetPath = (item.path ?? item.filename)?.trim();
            if (!targetPath) {
              throw new Error('Each item in upserts must specify path or filename.');
            }
            if (item.local_path) {
              const collected = await collectLocalFiles(config, ctx, {
                paths: [item.local_path],
                preservePaths: false,
              });
              if (collected.errorResult) {
                return collected.errorResult;
              }
              if (collected.files.length === 0) {
                const reason = collected.skipped[0]?.reason ?? 'file unreadable or excluded';
                throw new Error(`Cannot read local_path "${item.local_path}": ${reason}`);
              }
              const localFile = collected.files[0];
              const cleanPath = targetPath.replace(/\\/g, '/').replace(/^\/+/, '');
              const filename = cleanPath.split('/').pop() || localFile.filename;
              const partName = `file_${multipartFiles.length}`;
              multipartFiles.push({
                part: partName,
                filename,
                path: cleanPath,
                content: localFile.buffer,
              });
              inlineUpserts.push({
                path: cleanPath,
                filename,
                part: partName,
                ...(item.is_binary !== undefined ? { is_binary: item.is_binary } : {}),
                ...(item.is_primary !== undefined ? { is_primary: item.is_primary } : {}),
                ...(item.language !== undefined ? { language: item.language } : {}),
              });
            } else {
              inlineUpserts.push({
                path: targetPath,
                ...(item.filename ? { filename: item.filename } : {}),
                ...(item.content !== undefined ? { content: item.content } : {}),
                ...(item.content_base64 !== undefined ? { content_base64: item.content_base64 } : {}),
                ...(item.is_binary !== undefined ? { is_binary: item.is_binary } : {}),
                ...(item.is_primary !== undefined ? { is_primary: item.is_primary } : {}),
                ...(item.language !== undefined ? { language: item.language } : {}),
              });
            }
          }

          const payload: CreateRevisionRequest = {
            ...(baseVersion !== undefined ? { base_version: baseVersion } : {}),
            ...(parsed.entry_uid ? { entry_uid: parsed.entry_uid } : {}),
            ...(parsed.audience_generation !== undefined ? { audience_generation: parsed.audience_generation } : {}),
            ...(parsed.idempotency_key ? { idempotency_key: parsed.idempotency_key } : {}),
            ...(message !== undefined ? { change_summary: message, message } : {}),
            ...(primaryPath !== undefined ? { primary_path: primaryPath } : {}),
            ...(parsed.restore_from_version !== undefined
              ? { restore_from_version: parsed.restore_from_version }
              : {}),
            ...(inlineUpserts.length > 0 ? { upsert_files: inlineUpserts } : {}),
            ...(renames.length > 0 ? { renames } : {}),
            ...(removePaths.length > 0 ? { remove_paths: removePaths } : {}),
          };

          const opts = {
            ...(parsed.if_match ? { if_match: parsed.if_match } : {}),
            ...(parsed.idempotency_key ? { idempotency_key: parsed.idempotency_key } : {}),
          };

          if (multipartFiles.length > 0) {
            revisionResult = await client.createRevisionMultipart(
              slug,
              payload,
              multipartFiles,
              opts,
              ctx.userToken,
              'update_entry',
            );
          } else {
            revisionResult = await client.createRevision(
              slug,
              payload,
              opts,
              ctx.userToken,
              'update_entry',
            );
          }
        }

        let metadataResult: Record<string, unknown> | undefined;
        if (hasMetadataUpdate) {
          const updated = await client.updateEntryMetadata(slug, metadataUpdate, ctx.userToken, 'update_entry');
          metadataResult = {
            slug: updated.slug,
            summary: updated.summary,
            tags: updated.tags,
            expires_at: updated.expires_at,
          };
        }

        const publicBase = (config.publicUrl || config.recteonUrl).replace(/\/+$/, '');
        const output: Record<string, unknown> = revisionResult
          ? {
              ...revisionResult,
              view_url: `${publicBase}/${revisionResult.slug}`,
              ...(revisionResult.pinned_url ? { pinned_full_url: `${publicBase}${revisionResult.pinned_url}` } : {}),
              ...(metadataResult ? { metadata_updated: metadataResult } : {}),
            }
          : {
              slug,
              status: 'metadata_updated',
              metadata_updated: metadataResult,
              view_url: `${publicBase}/${slug}`,
            };

        return {
          content: [{ type: 'text', text: JSON.stringify(output, null, 2) }],
          structuredContent: output,
        };
      } catch (error) {
        if (error instanceof RecteonApiError && (error.status === 428 || error.status === 409 || error.status === 412)) {
          const bodyObj = (error.body && typeof error.body === 'object' ? error.body : {}) as Record<string, unknown>;
          const currentVersion =
            error.details?.current_version ??
            bodyObj.current_version;
          const msg = typeof bodyObj.message === 'string' ? bodyObj.message : error.message;
          return buildConflictErrorResult(error.status, error.errorCode, msg, currentVersion, error.details);
        }
        if (error instanceof EntryRefError) {
          return {
            content: [{ type: 'text', text: error.message }],
            isError: true,
          };
        }
        return translateError(error, 'update entry');
      }
    },
  };
};
