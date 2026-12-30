import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type { ServerConfig } from '../config.js';
import type { SessionContext, ToolDefinition, ToolResult } from '../types.js';
import {
  collectLocalFiles,
  formatSize,
  formatSkipped,
} from '../lib/localFiles.js';
import { translateError } from './utils.js';

const schema = z.object({
  slug: z.string().min(1),
  paths: z.array(z.string().min(1)).min(1).max(50),
  path_prefix: z.string().min(1).optional(),
  preserve_paths: z.boolean().optional(),
  base_dir: z.string().min(1).optional(),
  include_patterns: z.array(z.string()).optional(),
  exclude_patterns: z.array(z.string()).optional(),
  idempotency_key: z.string().min(1).max(128).optional(),
});

export const appendFilesTool = (client: RecteonClient, config: ServerConfig): ToolDefinition => ({
  name: 'append_files',
  description: `Append local files or directories to an existing Recteon entry (local mode only, append-only).

IMPORTANT USAGE:
- Reuses the exact same path security rules as publish_files (absolute paths, allowlist, sensitive-file denylist, namespace mapping).
- Append-only: never overwrites existing files, never deletes files, never changes primary file or visibility.
- Uploads directly via authenticated multipart POST /api/v1/entries/{slug}/files without minting short-lived upload tokens.
- Pass preserve_paths=true (and optional base_dir) when appending explicit files across multiple subdirectories to preserve relative paths.`,
  inputSchema: {
    type: 'object',
    properties: {
      slug: { type: 'string', description: 'Target existing entry slug' },
      paths: {
        type: 'array',
        items: { type: 'string' },
        description: 'Absolute paths to files or directories to append',
      },
      path_prefix: {
        type: 'string',
        description: 'Optional relative directory prefix prepended to appended file paths (e.g. "assets")',
      },
      preserve_paths: {
        type: 'boolean',
        description: 'Optional (default false). Preserve relative directory structure across explicit multi-file inputs.',
      },
      base_dir: {
        type: 'string',
        description: 'Optional absolute base directory for computing relative paths (implies preserve_paths=true).',
      },
      include_patterns: {
        type: 'array',
        items: { type: 'string' },
        description: 'Filename globs to include (e.g. ["*.png", "*.pdf"])',
      },
      exclude_patterns: {
        type: 'array',
        items: { type: 'string' },
        description: 'Filename globs to exclude',
      },
      idempotency_key: {
        type: 'string',
        description: 'Optional Idempotency-Key header for safe retries.',
      },
    },
    required: ['slug', 'paths'],
  },
  handler: async (args: unknown, ctx: SessionContext): Promise<ToolResult> => {
    try {
      const params = schema.parse(args);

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
        },
        ctx.userToken,
        'append_files',
      );

      // Map backend authoritative sha256 by canonical path
      const backendByPath = new Map<string, { sha256?: string | null; size: number }>();
      let primaryPath: string | null = null;
      for (const bf of updated.files ?? []) {
        const key = bf.path || bf.filename;
        backendByPath.set(key, { sha256: bf.sha256, size: bf.size });
        if (bf.is_primary) {
          primaryPath = key;
        }
      }

      let text = `OK: 已追加 ${collected.files.length} 个文件到条目 ${updated.slug}\n`;
      for (const f of collected.files) {
        const effectivePath = params.path_prefix
          ? `${params.path_prefix.replace(/^\/+|\/+$/g, '')}/${f.relPath}`
          : f.relPath;
        const sha = backendByPath.get(effectivePath)?.sha256 ?? f.sha256;
        text += `  ${effectivePath} (${formatSize(f.size)}, sha256: ${sha})\n`;
      }
      if (collected.flatteningWarning) {
        text += `\n⚠️ ${collected.flatteningWarning}\n`;
      }
      if (collected.skipped.length > 0) {
        text += formatSkipped(collected.skipped);
      }
      text += `Link: ${config.publicUrl}/${updated.slug}`;
      text += `\nRaw URL: ${config.publicUrl}/api/v1/entries/${updated.slug}/raw`;
      text += `\nZIP Download: ${config.publicUrl}/api/v1/entries/${updated.slug}/download`;
      if (primaryPath) {
        text += `\nPrimary: ${primaryPath}`;
      }
      text += `\nTotal Files: ${updated.files?.length ?? collected.files.length}`;
      text += `\nVisibility: ${updated.is_public ? 'public' : 'private'}`;

      return { content: [{ type: 'text', text }] };
    } catch (error) {
      return translateError(error, 'append files');
    }
  },
});
