import { z } from 'zod';
import { pino } from 'pino';
import type { RecteonClient } from '../client.js';
import type { ServerConfig } from '../config.js';
import type { SessionContext, ToolDefinition, ToolResult } from '../types.js';
import {
  collectLocalFiles,
  formatSkipped,
  formatSize,
  translatePath,
} from '../lib/localFiles.js';
import { translateError } from './utils.js';

export { translatePath };

const logger = pino({
  level: process.env.LOG_LEVEL || 'info',
  transport: process.env.NODE_ENV === 'development'
    ? { target: 'pino-pretty' }
    : undefined,
});

export type ProgressToken = string | number;

export interface ProgressNotification {
  method: 'notifications/progress';
  params: {
    progressToken: ProgressToken;
    progress: number;
    total?: number;
    message?: string;
  };
}

export interface PublishFilesExtra {
  _meta?: {
    progressToken?: ProgressToken;
    [key: string]: unknown;
  };
  sendNotification?: (notification: ProgressNotification) => Promise<void> | void;
}

export interface PublishFilesToolDefinition extends Omit<ToolDefinition, 'handler'> {
  handler: (args: unknown, ctx: SessionContext, extra?: PublishFilesExtra) => Promise<ToolResult>;
}

function createProgressEmitter(extra?: PublishFilesExtra) {
  const progressToken = extra?._meta?.progressToken;
  const sendNotification = extra?.sendNotification;
  if (progressToken === undefined || progressToken === null || typeof sendNotification !== 'function') {
    return async (_progress: number, _total: number, _message: string): Promise<void> => {};
  }
  return async (progress: number, total: number, message: string): Promise<void> => {
    try {
      await sendNotification({
        method: 'notifications/progress',
        params: {
          progressToken,
          progress,
          total,
          message,
        },
      });
    } catch (err) {
      logger.debug({ err, progressToken, progress, total }, 'progress notification failed');
    }
  };
}

const schema = z.object({
  summary: z.string().min(1).max(500),
  paths: z.array(z.string().min(1)).min(1).max(50),
  slug: z.string().optional(),
  tags: z.array(z.string()).optional(),
  is_public: z.boolean().optional(),
  expires_in: z.string().optional(),
  idempotency_key: z.string().min(1).max(128).optional(),
  team_id: z.string().optional(),
  team_ids: z.array(z.string().min(1)).optional(),
  include_patterns: z.array(z.string()).optional(),
  exclude_patterns: z.array(z.string()).optional(),
  primary_path: z.string().min(1).optional(),
  preserve_paths: z.boolean().optional(),
  base_dir: z.string().min(1).optional(),
});

export const publishFilesTool = (client: RecteonClient, config: ServerConfig): PublishFilesToolDefinition => ({
  name: 'publish_files',
  description: `Publish local files or directories to Recteon. MCP Server reads files directly.

IMPORTANT USAGE:
- To publish ONE file, pass that file's absolute path.
- Passing a DIRECTORY publishes files under it recursively. Do this only when you intentionally want to publish a directory tree.
- For explicit multi-file paths across multiple subdirectories (e.g. HTML + relative CSS/JS/images or same-name files in different folders), pass preserve_paths=true (and optional base_dir) to keep relative directory structure instead of flattening by filename.
- Honest failure: if any explicitly specified path is relative, missing, or exceeds size limits, the entire request fails (isError=true) rather than silently dropping files.
- For Agent-generated content: first write it to a file (prefer cwd or system temp dir), then publish that file path only.
- Do NOT pass the project root unless you intend to publish multiple project files.

PATH RULES:
- Paths must be absolute.
- Default allowed bases: process.cwd() and os.tmpdir() only.
- $HOME is NOT allowed by default; configure server.allowed_paths for extra directories.
- server.trust_all_paths=true disables the allowlist, but sensitive paths are still blocked (best-effort; NOT a complete security boundary).
- Sensitive files such as .env, *.env, .npmrc, .pypirc, .git-credentials, ~/.ssh, ~/.aws, ~/.kube, *.pem/*.key are always blocked.

VISIBILITY:
- If is_public and team_id are omitted, the server applies your connected credential's default_team_id / default_visibility policy (default: PUBLIC only if no credential policy is set). Set is_public=false to force a private entry.

TEAM VISIBILITY:
- To publish to a team (visible to team members only):
  1. Call list_teams to see your teams
  2. Pass team_id from the result, e.g. {"team_id": "proj-a"}
- IMPORTANT: if you omit team_id and is_public, the server applies your connected credential's default_team_id/default_visibility policy (default: PUBLIC only if no credential policy is set).

Examples:
- Single file:   { "summary": "Fix", "paths": ["/project/fix.py"] }
- Generated doc: write_file("/tmp/intro.md") then { "summary": "Intro", "paths": ["/tmp/intro.md"] }
- Directory:     { "summary": "Docs", "paths": ["/project/docs/"], "include_patterns": ["*.md"] }
- Multi-dir:     { "summary": "Web demo", "paths": ["/project/index.html", "/project/assets/app.js"], "preserve_paths": true, "base_dir": "/project" }

Skipped automatically: .git, node_modules, __pycache__, .venv, dist, build

Docker/container: if cwd=/, configure server.allowed_paths or set trust_all_paths=true.
Troubleshooting: run 'recteon-mcp config verify' to check config and file access.
Namespace: use X-Recteon-Namespace header when Agent runs in a container with path_namespaces configured.`,
  inputSchema: {
    type: 'object',
    properties: {
      summary: { type: 'string', description: 'Entry summary/description' },
      paths: {
        type: 'array',
        items: { type: 'string' },
        description: 'Absolute paths to files or directories (directories scanned recursively)',
      },
      slug: { type: 'string', description: 'Custom URL slug (auto-generated if not provided)' },
      tags: { type: 'array', items: { type: 'string' } },
      is_public: { type: 'boolean', description: 'Whether entry is public. Omit to follow your connected credential default_visibility policy (default: PUBLIC only if unset).' },
      team_id: { type: 'string', description: 'Legacy single team slug alias (prefer team_ids). Omit to follow your credential default_team_id / default_visibility policy (or is_public if explicitly set). Call list_teams to see your teams first.' },
      team_ids: { type: 'array', items: { type: 'string' }, description: 'List of team slugs to publish to (read-only visible to members of all specified teams; mutually exclusive with is_public=true). Omit to follow credential defaults.' },
      expires_in: { type: 'string', description: 'Expiration duration (e.g., "7d", "1h"). Default: configured on server. Use "0" for no expiration.' },
      idempotency_key: { type: 'string', description: 'Idempotency key for safe retries. Same key with identical payload returns the existing entry.' },
      include_patterns: {
        type: 'array', items: { type: 'string' },
        description: 'Filename globs to include (e.g., ["*.py", "*.md"])',
      },
      exclude_patterns: {
        type: 'array', items: { type: 'string' },
        description: 'Filename globs to exclude',
      },
      primary_path: {
        type: 'string',
        description: 'Optional relative path or filename of the primary file to display by default in multi-file entries',
      },
      preserve_paths: {
        type: 'boolean',
        description: 'Optional (default false). Preserve relative directory structure across explicit multi-file paths.',
      },
      base_dir: {
        type: 'string',
        description: 'Optional absolute base directory for computing relative paths (implies preserve_paths=true).',
      },
    },
    required: ['summary', 'paths'],
  },
  handler: async (args: unknown, ctx: SessionContext, extra?: PublishFilesExtra): Promise<ToolResult> => {
    try {
      const params = schema.parse(args);
      const emitProgress = createProgressEmitter(extra);

      const collected = await collectLocalFiles(config, ctx, {
        paths: params.paths,
        preservePaths: params.preserve_paths,
        baseDir: params.base_dir,
        includePatterns: params.include_patterns,
        excludePatterns: params.exclude_patterns,
        onProgress: emitProgress,
      });

      if (collected.errorResult) {
        return collected.errorResult;
      }

      const files = collected.files.map((f) => f.entryFile);

      // 发布——省略 is_public 时交由服务端应用凭证默认发布策略
      const entry = await client.createEntry({
        summary: params.summary,
        files,
        slug: params.slug,
        tags: params.tags,
        is_public: params.is_public,
        expires_in: params.expires_in,
        ...(params.idempotency_key !== undefined ? { idempotency_key: params.idempotency_key } : {}),
        team_id: params.team_id,
        ...(params.team_ids !== undefined ? { team_ids: params.team_ids } : {}),
        ...(params.primary_path !== undefined ? { primary_path: params.primary_path } : {}),
      }, ctx.userToken);

      await emitProgress(collected.files.length + 2, collected.files.length + 2, `Uploaded ${files.length} file(s)`);

      const backendByPath = new Map<string, { sha256?: string | null; is_primary?: boolean }>();
      let resolvedPrimary: string | undefined = params.primary_path;
      for (const bf of entry.files ?? []) {
        const key = bf.path || bf.filename;
        backendByPath.set(key, { sha256: bf.sha256, is_primary: bf.is_primary });
        if (bf.is_primary && !resolvedPrimary) {
          resolvedPrimary = key;
        }
      }

      // 构造统一回执
      let text = `OK: 已发布 ${collected.files.length} 个文件\n`;
      for (const f of collected.files) {
        const sha = backendByPath.get(f.relPath)?.sha256 ?? f.sha256;
        text += `  ${f.relPath} (${formatSize(f.size)}, sha256: ${sha})\n`;
      }
      if (collected.flatteningWarning) {
        text += `\n⚠️ ${collected.flatteningWarning}\n`;
      }
      if (collected.skipped.length > 0) {
        text += formatSkipped(collected.skipped);
      }
      text += `Link: ${config.publicUrl}/${entry.slug}`;
      text += `\nRaw URL: ${config.publicUrl}/api/v1/entries/${entry.slug}/raw`;
      text += `\nZIP Download: ${config.publicUrl}/api/v1/entries/${entry.slug}/download`;
      text += `\nAdd Files URL: ${config.publicUrl}/${entry.slug}?action=upload`;
      if (resolvedPrimary) {
        text += `\nPrimary: ${resolvedPrimary}`;
      }
      text += `\nVisibility: ${entry.is_public ? 'public' : 'private'}`;
      const publishedTeams = entry.teams?.length
        ? entry.teams.map((t) => t.slug)
        : (params.team_ids?.length
          ? params.team_ids
          : (entry.team?.slug ? [entry.team.slug] : (params.team_id ? [params.team_id] : [])));
      if (publishedTeams.length > 0) {
        text += `\nTeams: ${publishedTeams.join(', ')}`;
      }
      if (entry.expires_at) {
        const expiresDate = new Date(entry.expires_at);
        text += `\nExpires: ${expiresDate.toISOString().slice(0, 10)}`;
      } else {
        text += `\nExpires: never`;
      }

      return { content: [{ type: 'text', text }] };
    } catch (error) {
      return translateError(error, 'publish files');
    }
  },
});
