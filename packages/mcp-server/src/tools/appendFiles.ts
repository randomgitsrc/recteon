import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type { ServerConfig } from '../config.js';
import type { EntryResponse, SessionContext, ToolDefinition, ToolResult } from '../types.js';
import {
  collectLocalFiles,
  formatSize,
  formatSkipped,
} from '../lib/localFiles.js';
import { translateError } from './utils.js';

const copyFilesFromSchema = z.object({
  source_slug: z.string().min(1).max(64),
  files: z.array(z.string().min(1)).optional(),
});

const inlineFileSchema = z.object({
  filename: z.string().min(1),
  content: z.string(),
  path: z.string().optional(),
});

const localSchema = z.object({
  slug: z.string().min(1),
  paths: z.array(z.string().min(1)).min(1).max(50).optional(),
  files: z.array(inlineFileSchema).min(1).max(50).optional(),
  copy_files_from: copyFilesFromSchema.optional(),
  path_prefix: z.string().min(1).optional(),
  preserve_paths: z.boolean().optional(),
  base_dir: z.string().min(1).optional(),
  include_patterns: z.array(z.string()).optional(),
  exclude_patterns: z.array(z.string()).optional(),
  idempotency_key: z.string().min(1).max(128).optional(),
}).superRefine((val, ctx) => {
  const hasPaths = (val.paths?.length ?? 0) > 0;
  const hasFiles = (val.files?.length ?? 0) > 0;
  const hasCopy = val.copy_files_from !== undefined;
  if (!hasPaths && !hasFiles && !hasCopy) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ['files'],
      message: 'At least one of paths, files, or copy_files_from is required',
    });
  }
  if (hasPaths && hasFiles) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ['files'],
      message: 'Provide either local paths or inline files in a single append_files call, not both',
    });
  }
});

const remoteSchema = z.object({
  slug: z.string().min(1),
  files: z.array(inlineFileSchema).min(1).max(50).optional(),
  copy_files_from: copyFilesFromSchema.optional(),
  idempotency_key: z.string().min(1).max(128).optional(),
}).superRefine((val, ctx) => {
  const hasFiles = (val.files?.length ?? 0) > 0;
  const hasCopy = val.copy_files_from !== undefined;
  if (!hasFiles && !hasCopy) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ['files'],
      message: 'At least one of files or copy_files_from is required',
    });
  }
});

function formatAuthoritativeReceipt(
  updated: EntryResponse,
  publicUrl: string,
  addedCount: number,
  extraLines: string[] = [],
  explicitEntries?: Array<{ path: string; size: number; sha256?: string | null }>,
): string {
  const base = publicUrl.replace(/\/$/, '');
  const primaryFile = updated.files?.find((bf) => bf.is_primary);
  const primaryPath = primaryFile ? (primaryFile.path || primaryFile.filename) : null;

  let text = `OK: 已追加 ${addedCount} 个文件到条目 ${updated.slug}\n`;
  if (explicitEntries && explicitEntries.length > 0) {
    for (const item of explicitEntries) {
      const shaPart = item.sha256 ? `, sha256: ${item.sha256}` : '';
      text += `  ${item.path} (${formatSize(item.size)}${shaPart})\n`;
    }
  } else if (Array.isArray(updated.files) && updated.files.length > 0) {
    for (const bf of updated.files) {
      const label = bf.path || bf.filename;
      const shaPart = bf.sha256 ? `, sha256: ${bf.sha256}` : '';
      text += `  ${label} (${formatSize(bf.size)}${shaPart})\n`;
    }
  }
  for (const line of extraLines) {
    text += line;
  }
  text += `Link: ${base}/${updated.slug}`;
  text += `\nRaw URL: ${base}/api/v1/entries/${updated.slug}/raw`;
  text += `\nZIP Download: ${base}/api/v1/entries/${updated.slug}/download`;
  if (primaryPath) {
    text += `\nPrimary: ${primaryPath}`;
  }
  text += `\nTotal Files: ${updated.files?.length ?? addedCount}`;
  text += `\nVisibility: ${updated.is_public ? 'public' : 'private'}`;
  return text;
}

function resolveJsonAppendReceiptArgs(
  updated: EntryResponse,
  params: { files?: Array<unknown>; copy_files_from?: { files?: string[] } },
): { addedCount: number; explicitEntries?: Array<{ path: string; size: number; sha256?: string | null }> } {
  const addedCount =
    updated.added_file_count
    ?? updated.added_files?.length
    ?? (
      params.copy_files_from === undefined || params.copy_files_from.files !== undefined
        ? (params.files?.length ?? 0) + (params.copy_files_from?.files?.length ?? 0)
        : (updated.files?.length ?? 0)
    );

  let explicitEntries: Array<{ path: string; size: number; sha256?: string | null }> | undefined;
  if (Array.isArray(updated.added_files) && updated.added_files.length > 0 && Array.isArray(updated.files)) {
    const addedSet = new Set(updated.added_files);
    const matched = updated.files
      .filter((bf) => addedSet.has(bf.path || bf.filename))
      .map((bf) => ({ path: bf.path || bf.filename, size: bf.size, sha256: bf.sha256 }));
    if (matched.length > 0) {
      explicitEntries = matched;
    }
  }
  return { addedCount, explicitEntries };
}

// contract: G15-C4, G15-C5
export const appendFilesTool = (client: RecteonClient, config: ServerConfig): ToolDefinition => {
  const isLocal = config.mode === 'local';

  const properties: Record<string, unknown> = {
    slug: { type: 'string', description: 'Target existing entry slug' },
    files: {
      type: 'array',
      description: 'Inline UTF-8 text files to append (append-only, available in both local and remote modes).',
      items: {
        type: 'object',
        properties: {
          filename: { type: 'string', description: 'Filename (e.g., "notes.md", "script.py")' },
          content: { type: 'string', description: 'UTF-8 text file content' },
          path: { type: 'string', description: 'Optional relative path or subdirectory' },
        },
        required: ['filename', 'content'],
      },
    },
    copy_files_from: {
      type: 'object',
      description: 'Server-side zero-copy reuse: copy files from another readable entry without transferring bytes through the MCP server.',
      properties: {
        source_slug: { type: 'string', description: 'Slug of the source entry to copy files from' },
        files: {
          type: 'array',
          items: { type: 'string' },
          description: 'Optional relative paths or unambiguous filenames to copy (copies all files if omitted)',
        },
      },
      required: ['source_slug'],
    },
    idempotency_key: {
      type: 'string',
      description: 'Optional Idempotency-Key header for safe retries.',
    },
  };

  if (isLocal) {
    properties.paths = {
      type: 'array',
      items: { type: 'string' },
      description: 'Absolute paths to local files or directories to append (local mode only)',
    };
    properties.path_prefix = {
      type: 'string',
      description: 'Optional relative directory prefix prepended to appended local file paths (e.g. "assets")',
    };
    properties.preserve_paths = {
      type: 'boolean',
      description: 'Optional (default false). Preserve relative directory structure across explicit multi-file inputs.',
    };
    properties.base_dir = {
      type: 'string',
      description: 'Optional absolute base directory for computing relative paths (implies preserve_paths=true).',
    };
    properties.include_patterns = {
      type: 'array',
      items: { type: 'string' },
      description: 'Filename globs to include (e.g. ["*.png", "*.pdf"])',
    };
    properties.exclude_patterns = {
      type: 'array',
      items: { type: 'string' },
      description: 'Filename globs to exclude',
    };
  }

  return {
    name: 'append_files',
    description: isLocal
      ? `Append files to an existing Recteon entry (append-only). Supports local paths (multipart), inline UTF-8 text files (JSON), and server-side zero-copy copy_files_from.`
      : `Append inline UTF-8 text files or server-side zero-copy copy_files_from files to an existing Recteon entry (append-only). For binary files, use create_upload_session.`,
    inputSchema: {
      type: 'object',
      properties,
      required: ['slug'],
    },
    handler: async (args: unknown, ctx: SessionContext): Promise<ToolResult> => {
      try {
        if (!isLocal) {
          // Reject local-only 'paths' explicitly if a remote caller tries to pass it.
          if (args && typeof args === 'object' && 'paths' in args && (args as Record<string, unknown>).paths !== undefined) {
            return {
              content: [{ type: 'text', text: 'Local file paths are not supported in remote mode. Use inline files or copy_files_from (or create_upload_session for binaries).' }],
              isError: true,
            };
          }
          const params = remoteSchema.parse(args);
          const updated = await client.appendFilesJson(
            params.slug,
            {
              ...(params.files ? { files: params.files } : {}),
              ...(params.copy_files_from ? { copy_files_from: params.copy_files_from } : {}),
            },
            { idempotency_key: params.idempotency_key },
            ctx.userToken,
            'append_files',
          );
          const { addedCount, explicitEntries } = resolveJsonAppendReceiptArgs(updated, params);
          const text = formatAuthoritativeReceipt(updated, config.publicUrl, addedCount, [], explicitEntries);
          return { content: [{ type: 'text', text }] };
        }

        const params = localSchema.parse(args);

        // Local JSON mode: inline files and/or copy_files_from without local paths.
        if (!params.paths || params.paths.length === 0) {
          const updated = await client.appendFilesJson(
            params.slug,
            {
              ...(params.files ? { files: params.files } : {}),
              ...(params.copy_files_from ? { copy_files_from: params.copy_files_from } : {}),
            },
            { idempotency_key: params.idempotency_key },
            ctx.userToken,
            'append_files',
          );
          const { addedCount, explicitEntries } = resolveJsonAppendReceiptArgs(updated, params);
          const text = formatAuthoritativeReceipt(updated, config.publicUrl, addedCount, [], explicitEntries);
          return { content: [{ type: 'text', text }] };
        }

        // Local multipart mode (100% backward compatible with paths).
        const collected = await collectLocalFiles(config, ctx, {
          paths: params.paths,
          preservePaths: params.preserve_paths,
          baseDir: params.base_dir,
          includePatterns: params.include_patterns,
          excludePatterns: params.exclude_patterns,
        });

        if (collected.errorResult) {
          return collected.errorResult;
        }

        const updated = await client.appendFiles(
          params.slug,
          collected.files.map((f) => ({
            filename: f.filename,
            path: f.relPath,
            content: f.buffer,
          })),
          {
            idempotency_key: params.idempotency_key,
            path_prefix: params.path_prefix,
            ...(params.copy_files_from ? { copy_files_from: params.copy_files_from } : {}),
          },
          ctx.userToken,
          'append_files',
        );

        const backendByPath = new Map<string, { sha256?: string | null; size: number }>();
        for (const bf of updated.files ?? []) {
          const key = bf.path || bf.filename;
          backendByPath.set(key, { sha256: bf.sha256, size: bf.size });
        }

        const explicitEntries = collected.files.map((f) => {
          const effectivePath = params.path_prefix
            ? `${params.path_prefix.replace(/^\/+|\/+$/g, '')}/${f.relPath}`
            : f.relPath;
          const sha = backendByPath.get(effectivePath)?.sha256 ?? f.sha256;
          return { path: effectivePath, size: f.size, sha256: sha };
        });

        const extraLines: string[] = [];
        if (collected.flatteningWarning) {
          extraLines.push(`\n⚠️ ${collected.flatteningWarning}\n`);
        }
        if (collected.skipped.length > 0) {
          extraLines.push(formatSkipped(collected.skipped));
        }

        const text = formatAuthoritativeReceipt(
          updated,
          config.publicUrl,
          collected.files.length,
          extraLines,
          explicitEntries,
        );
        return { content: [{ type: 'text', text }] };
      } catch (error) {
        return translateError(error, 'append files');
      }
    },
  };
};
