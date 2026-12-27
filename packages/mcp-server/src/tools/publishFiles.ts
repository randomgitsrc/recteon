import { z } from 'zod';
import { promises as fs } from 'fs';
import * as path from 'path';
import * as os from 'os';
import { pino } from 'pino';
import type { RecteonClient } from '../client.js';
import type { ServerConfig } from '../config.js';
import type { EntryFile, SessionContext, ToolDefinition, ToolResult } from '../types.js';
import { translateError } from './utils.js';

const logger = pino({
  level: process.env.LOG_LEVEL || 'info',
  transport: process.env.NODE_ENV === 'development'
    ? { target: 'pino-pretty' }
    : undefined,
});

export function translatePath(
  inputPath: string,
  namespace: string | undefined,
  pathNamespaces: Record<string, Record<string, string>> | undefined,
): string {
  if (!namespace || !pathNamespaces) return inputPath;
  const mappings = pathNamespaces[namespace];
  if (!mappings) return inputPath;

  const sorted = Object.keys(mappings).sort((a, b) => b.length - a.length);
  for (const containerPath of sorted) {
    if (inputPath === containerPath) {
      return path.resolve(mappings[containerPath]);
    }
    if (inputPath.startsWith(containerPath + path.sep)) {
      const hostBase = path.resolve(mappings[containerPath]);
      const rest = inputPath.slice(containerPath.length);
      return hostBase + rest;
    }
  }
  return inputPath;
}

// ── 限制（对齐后端，考虑 base64 膨胀）──
const MAX_TEXT_FILE_BYTES = 7 * 1024 * 1024;       // 7MB
const MAX_BINARY_FILE_BYTES = 20 * 1024 * 1024;   // 20MB
const MAX_TOTAL_FILES = 50;
const MAX_TOTAL_BYTES = 100 * 1024 * 1024;        // 100MB

// ── 目录扫描跳过清单 ──
const SKIP_DIRS = new Set([
  '.git', 'node_modules', '__pycache__', '.venv', 'venv', 'dist', 'build',
  '.next', '.nuxt', 'coverage', '.DS_Store', '.tox',
]);

// ── 敏感路径 denylist（始终生效，best-effort）──
const SENSITIVE_PATTERNS: RegExp[] = [
  // Secret directories
  /\/\.ssh(?:\/|$)/,
  /\/\.gnupg(?:\/|$)/,
  /\/\.aws(?:\/|$)/,
  /\/\.kube(?:\/|$)/,
  /\/\.docker(?:\/|$)/,
  /\/\.config\/gcloud(?:\/|$)/,
  /\/\.config\/gh(?:\/|$)/,

  // Secret files and environment dumps
  /(?:^|\/)\.env(?:\.[^/]*)?$/,
  /\.env$/,
  /\/\.npmrc$/,
  /\/\.pypirc$/,
  /\/\.netrc$/,
  /\/\.git-credentials$/,
  /\/\.gitconfig$/,
  /\/(?:\.bash_history|\.zsh_history|\.fish_history)$/,

  // Cloud / IaC / editor credential stores (best-effort)
  /\/\.azure\/accessTokens\.json$/,
  /\/\.config\/sops\/age\/keys\.txt$/,
  /\/\.terraform\.d\/credentials\.tfrc\.json$/,
  /\/\.local\/share\/keyrings(?:\/|$)/,
  /\/\.config\/Code\/User\/settings\.json$/,

  // Key/cert extensions
  /\.(?:pem|key|p12|pfx)$/i,

  // System pseudo / protected trees (mainly protects trust_all_paths)
  /^\/proc(?:\/|$)/,
  /^\/sys(?:\/|$)/,
  /^\/dev(?:\/|$)/,
  /^\/run(?:\/|$)/,
  /^\/root(?:\/|$)/,
  /^\/etc(?:\/|$)/,
  /^\/var\/log(?:\/|$)/,

  // Browser profiles/cookies (common secrets)
  /\/\.mozilla(?:\/|$)/,
  /\/\.config\/google-chrome(?:\/|$)/,
  /\/\.config\/chromium(?:\/|$)/,
];

interface SkippedFile {
  path: string;
  reason: 'binary' | 'too_large' | 'not_allowed' | 'not_found';
}

interface CollectedFile {
  absPath: string;
  relPath: string;
  filename: string;
  size: number;
}

type RejectReason = 'sensitive' | 'out_of_scope' | 'tmp_owner';

/** 安全类失败：拒绝整个请求时抛出 */
class SecurityRejection extends Error {
  constructor(
    public readonly rejectPath: string,
    public readonly reason: RejectReason,
    public readonly detail: string,
  ) {
    super(rejectPath);
  }
}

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
  team_id: z.string().optional(),
  team_ids: z.array(z.string().min(1)).optional(),
  include_patterns: z.array(z.string()).optional(),
  exclude_patterns: z.array(z.string()).optional(),
  primary_path: z.string().min(1).optional(),
});

/** glob → 正则，只支持文件名通配（* 和 *.ext） */
function matchPattern(filename: string, pattern: string): boolean {
  const regex = new RegExp(
    '^' + pattern.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '[^/]*') + '$'
  );
  return regex.test(filename);
}

function matchesAny(filename: string, patterns: string[]): boolean {
  return patterns.some((p) => matchPattern(filename, p));
}

/** denylist 检查（对 realpath 后的路径） */
function isSensitive(absPath: string): boolean {
  return SENSITIVE_PATTERNS.some((p) => p.test(absPath));
}

/** allowlist 边界检查 */
function isWithinAllowed(absPath: string, allowedBases: string[]): boolean {
  if (allowedBases.length === 0) {
    return true; // trust_all_paths 模式
  }
  return allowedBases.some((base) => {
    const resolvedBase = path.resolve(base);
    return absPath === resolvedBase || absPath.startsWith(resolvedBase + path.sep);
  });
}

const STRICT_UTF8_DECODER = new TextDecoder('utf-8', { fatal: true });

/** 严格字节保真检测：全文件含 NUL 字节或非合法 UTF-8（如 GBK）一律走 content_base64 原始字节传输 */
function looksBinary(buf: Buffer): boolean {
  if (buf.includes(0)) {
    return true;
  }
  try {
    STRICT_UTF8_DECODER.decode(buf);
    return false;
  } catch {
    return true;
  }
}

/**
 * 递归扫描目录，收集文本文件。
 * 防环：用已访问 realpath 集合避免符号链接循环。
 */
async function scanDirectory(
  dirAbs: string,
  baseForRel: string,
  allowedBases: string[],
  visited: Set<string>,
  skipped: SkippedFile[],
  include?: string[],
  exclude?: string[],
): Promise<CollectedFile[]> {
  const out: CollectedFile[] = [];
  let entries: import('fs').Dirent[];
  try {
    entries = await fs.readdir(dirAbs, { withFileTypes: true });
  } catch {
    return out;
  }

  for (const entry of entries) {
    if (SKIP_DIRS.has(entry.name)) continue;

    const childPath = path.join(dirAbs, entry.name);
    let realChild: string;
    try {
      realChild = await fs.realpath(childPath);
    } catch {
      skipped.push({ path: childPath, reason: 'not_found' });
      continue;
    }

    // denylist（安全类 → 拒绝整个请求）
    if (isSensitive(realChild)) {
      throw new SecurityRejection(realChild, 'sensitive', '');
    }
    // allowlist（安全类 → 拒绝整个请求）
    if (!isWithinAllowed(realChild, allowedBases)) {
      throw new SecurityRejection(realChild, 'out_of_scope', '');
    }

    const stat = await fs.stat(realChild);

    if (stat.isDirectory()) {
      if (visited.has(realChild)) continue;  // 防环
      visited.add(realChild);
      const sub = await scanDirectory(realChild, baseForRel, allowedBases, visited, skipped, include, exclude);
      out.push(...sub);
    } else if (stat.isFile()) {
      const filename = entry.name;
      if (include && include.length > 0 && !matchesAny(filename, include)) continue;
      if (exclude && exclude.length > 0 && matchesAny(filename, exclude)) continue;

      if (stat.size > MAX_BINARY_FILE_BYTES) {
        skipped.push({ path: childPath, reason: 'too_large' });
        continue;
      }
      const relPath = path.relative(baseForRel, realChild);
      out.push({ absPath: realChild, relPath, filename, size: stat.size });
    }
  }
  return out;
}

function formatSecurityError(rejection: SecurityRejection, allowedBases: string[], mode: string): string {
  if (rejection.reason === 'sensitive') {
    return (
      `ERROR: 发布被拒绝：路径 ${rejection.rejectPath} 命中敏感文件保护规则。\n` +
      `该文件可能包含 token、密码、密钥、历史命令、浏览器 cookie 或系统凭证。\n` +
      `出于安全考虑，整个请求已取消。`
    );
  }

  if (rejection.reason === 'tmp_owner') {
    return (
      `ERROR: 发布被拒绝：路径 ${rejection.rejectPath} 不属于当前用户。\n` +
      `出于安全考虑，整个请求已取消。`
    );
  }

  // out_of_scope
  let detail = '';
  if (allowedBases.length > 0) {
    detail = allowedBases.map((b) => `  - ${b}`).join('\n');
  } else {
    detail = '  - (trust_all_paths: any path allowed)';
  }

  let modeLine = '';
  if (mode === 'trust_all_paths') {
    modeLine = '当前路径模式：trust_all_paths（跳过目录边界）\n';
  } else if (mode === 'allowed_paths') {
    modeLine = '当前路径模式：显式白名单模式（server.allowed_paths 已配置）\n';
  } else {
    modeLine = '当前路径模式：默认安全模式（未配置 server.allowed_paths）\n';
  }

  return (
    `ERROR: 发布被拒绝：路径 ${rejection.rejectPath} 超出允许范围。\n\n` +
    modeLine +
    `当前允许的基准目录：\n${detail}\n\n` +
    `如需访问其他目录，请选择一种方式：\n` +
    `  1) 推荐：配置 server.allowed_paths，例如：\n` +
    `     recteon-mcp config set server.allowed_paths '/home/kity/cclab:/b-dir:/tmp'\n` +
    `     recteon-mcp service restart\n` +
    `  2) 临时：把文件复制到上述任一目录后再发布\n` +
    `  3) 本机自用且完全信任时：设置 server.trust_all_paths=true（危险选项）\n\n` +
    `出于安全考虑，整个请求已取消。`
  );
}

export const publishFilesTool = (client: RecteonClient, config: ServerConfig): PublishFilesToolDefinition => ({
  name: 'publish_files',
  description: `Publish local files or directories to Recteon. MCP Server reads files directly.

IMPORTANT USAGE:
- To publish ONE file, pass that file's absolute path.
- Passing a DIRECTORY publishes files under it recursively. Do this only when you intentionally want to publish a directory tree.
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
    },
    required: ['summary', 'paths'],
  },
  handler: async (args: unknown, ctx: SessionContext, extra?: PublishFilesExtra): Promise<ToolResult> => {
    try {
      const params = schema.parse(args);

      const cwd = process.cwd();
      const isCwdRoot = path.resolve(cwd) === path.parse(cwd).root;
      if (isCwdRoot && !config.trustAllPaths && config.allowedPaths.length === 0) {
        return {
          content: [{
            type: 'text',
            text: 'ERROR: local 模式当前工作目录为文件系统根目录（/），且未配置 allowed_paths。\n' +
                  '原因：cwd 为根目录时默认允许范围过大，存在安全风险。\n' +
                  '解决方案：\n' +
                  '  1. 配置 server.allowed_paths 显式指定允许的目录\n' +
                  '  2. 或设置 server.trust_all_paths=true（危险，跳过路径白名单）\n' +
                  '  3. 或用 -w /tmp 等非根目录启动\n' +
                  '诊断：recteon-mcp config verify',
          }],
        };
      }

      // 解析路径策略
      const tmpDir = os.tmpdir();
      let allowedBases: string[];
      let pathMode: string;
      if (config.trustAllPaths) {
        allowedBases = []; // trust 模式下 isWithinAllowed 总返回 true
        pathMode = 'trust_all_paths';
      } else if (config.allowedPaths.length > 0) {
        allowedBases = config.allowedPaths.map((p) => path.resolve(p));
        pathMode = 'allowed_paths';
      } else {
        allowedBases = Array.from(new Set([cwd, tmpDir].map((p) => path.resolve(p))));
        pathMode = 'default';
      }

      const emitProgress = createProgressEmitter(extra);
      const skipped: SkippedFile[] = [];
      const collected: CollectedFile[] = [];
      const visited = new Set<string>();

      await emitProgress(0, params.paths.length + 2, `Scanning ${params.paths.length} path(s)...`);

      try {
        for (const inputPath of params.paths) {
          // 1. 必须绝对路径
          if (!path.isAbsolute(inputPath)) {
            skipped.push({ path: inputPath, reason: 'not_allowed' });
            continue;
          }

          // 1.5 namespace 路径翻译
          const translatedPath = translatePath(inputPath, ctx.namespace, ctx.pathNamespaces);

          // 2. stat 检查存在性（对翻译后路径）
          let stat: import('fs').Stats;
          try {
            stat = await fs.stat(translatedPath);
          } catch {
            skipped.push({ path: inputPath, reason: 'not_found' });
            continue;
          }

          // 3. realpath 解析符号链接（对翻译后路径）
          const realPath = await fs.realpath(translatedPath);

          // 4. denylist（安全类 → 拒绝整个请求）—— 对 realpath 后的路径
          if (isSensitive(realPath)) {
            logger.warn({ containerPath: inputPath, hostPath: realPath }, 'denylist rejected');
            throw new SecurityRejection(inputPath, 'sensitive', '');
          }

          // 5. allowlist 边界检查（安全类 → 拒绝整个请求）
          if (!isWithinAllowed(realPath, allowedBases)) {
            logger.warn({ containerPath: inputPath, hostPath: realPath }, 'allowlist rejected');
            throw new SecurityRejection(inputPath, 'out_of_scope', '');
          }

          if (stat.isDirectory()) {
            visited.add(realPath);
            const baseForRel = realPath;
            const files = await scanDirectory(
              realPath, baseForRel, allowedBases, visited, skipped,
              params.include_patterns, params.exclude_patterns,
            );
            collected.push(...files);
          } else if (stat.isFile()) {
            // /tmp 下 owner 检查（best-effort，TOCTOU 已知限制）
            if (realPath.startsWith(path.resolve(tmpDir) + path.sep)) {
              try {
                const st = await fs.stat(realPath);
                if (typeof process.getuid === 'function' && st.uid !== process.getuid()) {
                  throw new SecurityRejection(realPath, 'tmp_owner', '');
                }
              } catch {
                // 如果平台不支持 uid 检查，跳过
              }
            }

            const filename = path.basename(realPath);
            if (params.include_patterns?.length && !matchesAny(filename, params.include_patterns)) continue;
            if (params.exclude_patterns?.length && matchesAny(filename, params.exclude_patterns)) continue;
            if (stat.size > MAX_BINARY_FILE_BYTES) {
              skipped.push({ path: inputPath, reason: 'too_large' });
              continue;
            }
            collected.push({ absPath: realPath, relPath: filename, filename, size: stat.size });
          }
        }
      } catch (e) {
        if (e instanceof SecurityRejection) {
          return {
            content: [{
              type: 'text',
              text: formatSecurityError(e, allowedBases, pathMode),
            }],
          };
        }
        throw e;
      }

      // 文件数限制
      if (collected.length === 0) {
        return {
          content: [{
            type: 'text',
            text: `ERROR: 没有可发布的文件。\n${skipped.length > 0 ? formatSkipped(skipped) : '请检查路径是否正确。'}`,
          }],
        };
      }
      if (collected.length > MAX_TOTAL_FILES) {
        return {
          content: [{ type: 'text', text: `ERROR: 文件数 ${collected.length} 超过上限 ${MAX_TOTAL_FILES}。` }],
        };
      }

      const totalSteps = collected.length + 2;
      let completedSteps = 1;
      await emitProgress(completedSteps, totalSteps, `Scanned ${collected.length} file(s)`);

      // 读取内容 + 文本/二进制分类 + 总大小检查
      const files: EntryFile[] = [];
      let totalBytes = 0;
      for (let i = 0; i < collected.length; i++) {
        const cf = collected[i];
        const buf = await fs.readFile(cf.absPath);
        if (looksBinary(buf)) {
          if (buf.length > MAX_BINARY_FILE_BYTES) {
            skipped.push({ path: cf.absPath, reason: 'too_large' });
            completedSteps += 1;
            await emitProgress(completedSteps, totalSteps, `Skipped ${cf.relPath} (${i + 1}/${collected.length})`);
            continue;
          }
          totalBytes += buf.length;
          if (totalBytes > MAX_TOTAL_BYTES) {
            return {
              content: [{ type: 'text', text: `ERROR: 总大小超过 ${MAX_TOTAL_BYTES / 1024 / 1024}MB 限制。` }],
            };
          }
          files.push({
            filename: cf.filename,
            content_base64: buf.toString('base64'),
            path: cf.relPath,
          });
          completedSteps += 1;
          await emitProgress(completedSteps, totalSteps, `Read ${cf.relPath} (${i + 1}/${collected.length})`);
          continue;
        }
        totalBytes += buf.length;
        if (totalBytes > MAX_TOTAL_BYTES) {
          return {
            content: [{ type: 'text', text: `ERROR: 总大小超过 ${MAX_TOTAL_BYTES / 1024 / 1024}MB 限制。` }],
          };
        }
        files.push({
          filename: cf.filename,
          content: buf.toString('utf-8'),
          path: cf.relPath,
        });
        completedSteps += 1;
        await emitProgress(completedSteps, totalSteps, `Read ${cf.relPath} (${i + 1}/${collected.length})`);
      }

      if (files.length === 0) {
        return {
          content: [{
            type: 'text',
            text: `ERROR: 所有文件都被跳过。\n${formatSkipped(skipped)}`,
          }],
        };
      }

      // 发布——省略 is_public 时交由服务端应用凭证默认发布策略
      const entry = await client.createEntry({
        summary: params.summary,
        files,
        slug: params.slug,
        tags: params.tags,
        is_public: params.is_public,
        expires_in: params.expires_in,
        team_id: params.team_id,
        ...(params.team_ids !== undefined ? { team_ids: params.team_ids } : {}),
        ...(params.primary_path !== undefined ? { primary_path: params.primary_path } : {}),
      }, ctx.userToken);

      completedSteps += 1;
      await emitProgress(completedSteps, totalSteps, `Uploaded ${files.length} file(s)`);

      // 构造结果
      let text = `OK: 已发布 ${files.length} 个文件\n`;
      for (const f of files) {
        const size = f.content
          ? Buffer.byteLength(f.content, 'utf-8')
          : f.content_base64
            ? Math.floor(f.content_base64.length * 3 / 4)
            : 0;
        text += `  ${f.path} (${formatSize(size)})\n`;
      }
      if (skipped.length > 0) {
        text += formatSkipped(skipped);
      }
      text += `Link: ${config.publicUrl}/${entry.slug}`;
      text += `\nRaw URL: ${config.publicUrl}/api/v1/entries/${entry.slug}/raw`;
      text += `\nZIP Download: ${config.publicUrl}/api/v1/entries/${entry.slug}/download`;
      if (params.primary_path) {
        text += `\nPrimary: ${params.primary_path}`;
      }
      text += `\nVisibility: ${entry.is_public ? 'public' : 'private'}`;
      const publishedTeams = entry.teams?.length
        ? entry.teams.map((t) => t.slug)
        : (params.team_ids?.length ? params.team_ids : []);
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

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function formatSkipped(skipped: SkippedFile[]): string {
  const reasonText: Record<SkippedFile['reason'], string> = {
    binary: '二进制文件',
    too_large: `超过 ${MAX_BINARY_FILE_BYTES / 1024 / 1024}MB`,
    not_allowed: '路径无效或不允许',
    not_found: '文件不存在',
  };
  let s = `Skipped ${skipped.length} 个：\n`;
  for (const sk of skipped) {
    s += `  ${path.basename(sk.path)} — ${reasonText[sk.reason]}\n`;
  }
  return s;
}
