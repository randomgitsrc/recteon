import { promises as fs } from 'fs';
import * as path from 'path';
import * as os from 'os';
import * as crypto from 'crypto';
import { pino } from 'pino';
import type { ServerConfig } from '../config.js';
import type { EntryFile, SessionContext, ToolResult } from '../types.js';

const logger = pino({
  level: process.env.LOG_LEVEL || 'info',
  transport: process.env.NODE_ENV === 'development'
    ? { target: 'pino-pretty' }
    : undefined,
});

export const MAX_TEXT_FILE_BYTES = 7 * 1024 * 1024;       // 7MB
export const MAX_BINARY_FILE_BYTES = 20 * 1024 * 1024;    // 20MB
export const MAX_TOTAL_FILES = 50;
export const MAX_TOTAL_BYTES = 100 * 1024 * 1024;         // 100MB

export const SKIP_DIRS = new Set([
  '.git', 'node_modules', '__pycache__', '.venv', 'venv', 'dist', 'build',
  '.next', '.nuxt', 'coverage', '.DS_Store', '.tox',
]);

export const SENSITIVE_PATTERNS: RegExp[] = [
  /\/\.ssh(?:\/|$)/,
  /\/\.gnupg(?:\/|$)/,
  /\/\.aws(?:\/|$)/,
  /\/\.kube(?:\/|$)/,
  /\/\.docker(?:\/|$)/,
  /\/\.config\/gcloud(?:\/|$)/,
  /\/\.config\/gh(?:\/|$)/,
  /(?:^|\/)\.env(?:\.[^/]*)?$/,
  /\.env$/,
  /\/\.npmrc$/,
  /\/\.pypirc$/,
  /\/\.netrc$/,
  /\/\.git-credentials$/,
  /\/\.gitconfig$/,
  /\/(?:\.bash_history|\.zsh_history|\.fish_history)$/,
  /\/\.azure\/accessTokens\.json$/,
  /\/\.config\/sops\/age\/keys\.txt$/,
  /\/\.terraform\.d\/credentials\.tfrc\.json$/,
  /\/\.local\/share\/keyrings(?:\/|$)/,
  /\/\.config\/Code\/User\/settings\.json$/,
  /\.(?:pem|key|p12|pfx)$/i,
  /^\/proc(?:\/|$)/,
  /^\/sys(?:\/|$)/,
  /^\/dev(?:\/|$)/,
  /^\/run(?:\/|$)/,
  /^\/root(?:\/|$)/,
  /^\/etc(?:\/|$)/,
  /^\/var\/log(?:\/|$)/,
  /\/\.mozilla(?:\/|$)/,
  /\/\.config\/google-chrome(?:\/|$)/,
  /\/\.config\/chromium(?:\/|$)/,
];

export interface SkippedFile {
  path: string;
  reason: 'binary' | 'too_large' | 'not_allowed' | 'not_found';
}

export interface ExplicitPathError {
  path: string;
  reason: 'not_absolute' | 'not_found' | 'too_large' | 'outside_base_dir' | 'invalid_base_dir';
  detail: string;
}

export interface CollectedFile {
  absPath: string;
  relPath: string;
  filename: string;
  size: number;
  fromDirectory: boolean;
}

export interface PreparedLocalFile {
  filename: string;
  relPath: string;
  size: number;
  sha256: string;
  isBinary: boolean;
  buffer: Buffer;
  entryFile: EntryFile;
}

export type RejectReason = 'sensitive' | 'out_of_scope' | 'tmp_owner';

export class SecurityRejection extends Error {
  constructor(
    public readonly rejectPath: string,
    public readonly reason: RejectReason,
    public readonly detail: string,
  ) {
    super(rejectPath);
  }
}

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

function matchPattern(filename: string, pattern: string): boolean {
  const regex = new RegExp(
    '^' + pattern.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '[^/]*') + '$'
  );
  return regex.test(filename);
}

function matchesAny(filename: string, patterns: string[]): boolean {
  return patterns.some((p) => matchPattern(filename, p));
}

export function isSensitive(absPath: string): boolean {
  return SENSITIVE_PATTERNS.some((p) => p.test(absPath));
}

export function isWithinAllowed(absPath: string, allowedBases: string[]): boolean {
  if (allowedBases.length === 0) {
    return true;
  }
  return allowedBases.some((base) => {
    const resolvedBase = path.resolve(base);
    return absPath === resolvedBase || absPath.startsWith(resolvedBase + path.sep);
  });
}

const STRICT_UTF8_DECODER = new TextDecoder('utf-8', { fatal: true });

export function looksBinary(buf: Buffer): boolean {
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

export function computeSha256(buf: Buffer): string {
  return crypto.createHash('sha256').update(buf).digest('hex');
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function formatSkipped(skipped: SkippedFile[]): string {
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

export function formatSecurityError(rejection: SecurityRejection, allowedBases: string[], mode: string): string {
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

    if (isSensitive(realChild)) {
      throw new SecurityRejection(realChild, 'sensitive', '');
    }
    if (!isWithinAllowed(realChild, allowedBases)) {
      throw new SecurityRejection(realChild, 'out_of_scope', '');
    }

    const stat = await fs.stat(realChild);

    if (stat.isDirectory()) {
      if (visited.has(realChild)) continue;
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
      const relPath = path.relative(baseForRel, realChild).split(path.sep).join('/');
      out.push({ absPath: realChild, relPath, filename, size: stat.size, fromDirectory: true });
    }
  }
  return out;
}

function commonParentDir(absPaths: string[]): string {
  const dirs = absPaths.map((p) => path.dirname(p).split(path.sep));
  let common = dirs[0];
  for (let i = 1; i < dirs.length; i++) {
    let j = 0;
    while (j < common.length && j < dirs[i].length && common[j] === dirs[i][j]) {
      j++;
    }
    common = common.slice(0, j);
  }
  return common.length > 0 ? common.join(path.sep) || path.sep : path.sep;
}

export interface CollectLocalFilesOptions {
  paths: string[];
  preservePaths?: boolean;
  baseDir?: string;
  includePatterns?: string[];
  excludePatterns?: string[];
  onProgress?: (progress: number, total: number, message: string) => Promise<void>;
}

export interface CollectLocalFilesResult {
  errorResult?: ToolResult;
  files: PreparedLocalFile[];
  skipped: SkippedFile[];
  flatteningWarning?: string;
}

export async function collectLocalFiles(
  config: ServerConfig,
  ctx: SessionContext,
  opts: CollectLocalFilesOptions,
): Promise<CollectLocalFilesResult> {
  const cwd = process.cwd();
  const isCwdRoot = path.resolve(cwd) === path.parse(cwd).root;
  if (isCwdRoot && !config.trustAllPaths && config.allowedPaths.length === 0) {
    return {
      files: [],
      skipped: [],
      errorResult: {
        isError: true,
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
      },
    };
  }

  const tmpDir = os.tmpdir();
  let allowedBases: string[];
  let pathMode: string;
  if (config.trustAllPaths) {
    allowedBases = [];
    pathMode = 'trust_all_paths';
  } else if (config.allowedPaths.length > 0) {
    allowedBases = config.allowedPaths.map((p) => path.resolve(p));
    pathMode = 'allowed_paths';
  } else {
    allowedBases = Array.from(new Set([cwd, tmpDir].map((p) => path.resolve(p))));
    pathMode = 'default';
  }

  const skipped: SkippedFile[] = [];
  const explicitErrors: ExplicitPathError[] = [];
  const collected: CollectedFile[] = [];
  const visited = new Set<string>();

  if (opts.onProgress) {
    await opts.onProgress(0, opts.paths.length + 2, `Scanning ${opts.paths.length} path(s)...`);
  }

  // Validate optional base_dir if provided
  let resolvedBaseDir: string | null = null;
  if (opts.baseDir) {
    if (!path.isAbsolute(opts.baseDir)) {
      return {
        files: [],
        skipped: [],
        errorResult: {
          isError: true,
          content: [{ type: 'text', text: `ERROR: base_dir 必须是绝对路径：${opts.baseDir}` }],
        },
      };
    }
    const translatedBase = translatePath(opts.baseDir, ctx.namespace, ctx.pathNamespaces);
    try {
      const baseStat = await fs.stat(translatedBase);
      if (!baseStat.isDirectory()) {
        return {
          files: [],
          skipped: [],
          errorResult: {
            isError: true,
            content: [{ type: 'text', text: `ERROR: base_dir 不是目录：${opts.baseDir}` }],
          },
        };
      }
      resolvedBaseDir = await fs.realpath(translatedBase);
      if (isSensitive(resolvedBaseDir)) {
        throw new SecurityRejection(opts.baseDir, 'sensitive', '');
      }
      if (!isWithinAllowed(resolvedBaseDir, allowedBases)) {
        throw new SecurityRejection(opts.baseDir, 'out_of_scope', '');
      }
    } catch (e) {
      if (e instanceof SecurityRejection) {
        return {
          files: [],
          skipped: [],
          errorResult: {
            isError: true,
            content: [{ type: 'text', text: formatSecurityError(e, allowedBases, pathMode) }],
          },
        };
      }
      return {
        files: [],
        skipped: [],
        errorResult: {
          isError: true,
          content: [{ type: 'text', text: `ERROR: base_dir 不存在或无法访问：${opts.baseDir}` }],
        },
      };
    }
  }

  const preservePaths = Boolean(opts.preservePaths || resolvedBaseDir);

  try {
    for (const inputPath of opts.paths) {
      if (!path.isAbsolute(inputPath)) {
        explicitErrors.push({
          path: inputPath,
          reason: 'not_absolute',
          detail: '路径必须是绝对路径',
        });
        continue;
      }

      const translatedPath = translatePath(inputPath, ctx.namespace, ctx.pathNamespaces);

      let stat: import('fs').Stats;
      try {
        stat = await fs.stat(translatedPath);
      } catch {
        explicitErrors.push({
          path: inputPath,
          reason: 'not_found',
          detail: '文件或目录不存在',
        });
        continue;
      }

      const realPath = await fs.realpath(translatedPath);

      if (isSensitive(realPath)) {
        logger.warn({ containerPath: inputPath, hostPath: realPath }, 'denylist rejected');
        throw new SecurityRejection(inputPath, 'sensitive', '');
      }

      if (!isWithinAllowed(realPath, allowedBases)) {
        logger.warn({ containerPath: inputPath, hostPath: realPath }, 'allowlist rejected');
        throw new SecurityRejection(inputPath, 'out_of_scope', '');
      }

      if (stat.isDirectory()) {
        visited.add(realPath);
        const baseForRel = resolvedBaseDir ?? realPath;
        const files = await scanDirectory(
          realPath, baseForRel, allowedBases, visited, skipped,
          opts.includePatterns, opts.excludePatterns,
        );
        collected.push(...files);
      } else if (stat.isFile()) {
        if (realPath.startsWith(path.resolve(tmpDir) + path.sep)) {
          try {
            const st = await fs.stat(realPath);
            if (typeof process.getuid === 'function' && st.uid !== process.getuid()) {
              throw new SecurityRejection(realPath, 'tmp_owner', '');
            }
          } catch (uidErr) {
            if (uidErr instanceof SecurityRejection) throw uidErr;
          }
        }

        const filename = path.basename(realPath);
        if (opts.includePatterns?.length && !matchesAny(filename, opts.includePatterns)) continue;
        if (opts.excludePatterns?.length && matchesAny(filename, opts.excludePatterns)) continue;
        if (stat.size > MAX_BINARY_FILE_BYTES) {
          explicitErrors.push({
            path: inputPath,
            reason: 'too_large',
            detail: `超过单文件上限 ${MAX_BINARY_FILE_BYTES / 1024 / 1024}MB`,
          });
          continue;
        }
        collected.push({
          absPath: realPath,
          relPath: filename,
          filename,
          size: stat.size,
          fromDirectory: false,
        });
      }
    }
  } catch (e) {
    if (e instanceof SecurityRejection) {
      return {
        files: [],
        skipped,
        errorResult: {
          isError: true,
          content: [{ type: 'text', text: formatSecurityError(e, allowedBases, pathMode) }],
        },
      };
    }
    throw e;
  }

  // Honest delivery: never silently drop explicitly requested paths
  if (explicitErrors.length > 0) {
    const details = explicitErrors.map((err) => `  - ${err.path} (${err.detail})`).join('\n');
    return {
      files: [],
      skipped,
      errorResult: {
        isError: true,
        content: [{
          type: 'text',
          text: `ERROR: 请求的路径校验失败，已中止本次操作以避免不完整交付：\n${details}`,
        }],
      },
    };
  }

  // Resolve relative paths for explicit files when preserve_paths / base_dir is set,
  // or detect cross-directory flattening for explicit multi-file inputs.
  let flatteningWarning: string | undefined;
  const explicitFiles = collected.filter((c) => !c.fromDirectory);
  if (explicitFiles.length > 0) {
    if (preservePaths) {
      const base = resolvedBaseDir ?? commonParentDir(explicitFiles.map((f) => f.absPath));
      for (const ef of explicitFiles) {
        const rel = path.relative(base, ef.absPath).split(path.sep).join('/');
        if (rel.startsWith('../') || rel === '..' || path.isAbsolute(rel)) {
          return {
            files: [],
            skipped,
            errorResult: {
              isError: true,
              content: [{
                type: 'text',
                text: `ERROR: 文件 ${ef.absPath} 不在 base_dir (${base}) 之下，无法计算相对路径。`,
              }],
            },
          };
        }
        ef.relPath = rel;
      }
    } else if (explicitFiles.length > 1) {
      const parentDirs = new Set(explicitFiles.map((f) => path.dirname(f.absPath)));
      if (parentDirs.size > 1) {
        flatteningWarning =
          'Warning: 显式传入了跨多个子目录的文件且未开启 preserve_paths，已按文件名展平；' +
          '如需保留目录结构（如 HTML 相对资源依赖或同名文件），请传入 preserve_paths=true（可选 base_dir）。';
      }
    }
  }

  if (collected.length === 0) {
    return {
      files: [],
      skipped,
      errorResult: {
        isError: true,
        content: [{
          type: 'text',
          text: `ERROR: 没有可发布的文件。\n${skipped.length > 0 ? formatSkipped(skipped) : '请检查路径是否正确。'}`,
        }],
      },
    };
  }

  if (collected.length > MAX_TOTAL_FILES) {
    return {
      files: [],
      skipped,
      errorResult: {
        isError: true,
        content: [{ type: 'text', text: `ERROR: 文件数 ${collected.length} 超过上限 ${MAX_TOTAL_FILES}。` }],
      },
    };
  }

  const totalSteps = collected.length + 2;
  let completedSteps = 1;
  if (opts.onProgress) {
    await opts.onProgress(completedSteps, totalSteps, `Scanned ${collected.length} file(s)`);
  }

  const prepared: PreparedLocalFile[] = [];
  let totalBytes = 0;
  for (let i = 0; i < collected.length; i++) {
    const cf = collected[i];
    const buf = await fs.readFile(cf.absPath);
    const isBin = looksBinary(buf);
    if (buf.length > MAX_BINARY_FILE_BYTES) {
      if (!cf.fromDirectory) {
        return {
          files: [],
          skipped,
          errorResult: {
            isError: true,
            content: [{
              type: 'text',
              text: `ERROR: 文件 ${cf.absPath} 超过单文件上限 ${MAX_BINARY_FILE_BYTES / 1024 / 1024}MB。`,
            }],
          },
        };
      }
      skipped.push({ path: cf.absPath, reason: 'too_large' });
      completedSteps += 1;
      if (opts.onProgress) {
        await opts.onProgress(completedSteps, totalSteps, `Skipped ${cf.relPath} (${i + 1}/${collected.length})`);
      }
      continue;
    }

    totalBytes += buf.length;
    if (totalBytes > MAX_TOTAL_BYTES) {
      return {
        files: [],
        skipped,
        errorResult: {
          isError: true,
          content: [{ type: 'text', text: `ERROR: 总大小超过 ${MAX_TOTAL_BYTES / 1024 / 1024}MB 限制。` }],
        },
      };
    }

    const sha256 = computeSha256(buf);
    const entryFile: EntryFile = isBin
      ? { filename: cf.filename, content_base64: buf.toString('base64'), path: cf.relPath }
      : { filename: cf.filename, content: buf.toString('utf-8'), path: cf.relPath };

    prepared.push({
      filename: cf.filename,
      relPath: cf.relPath,
      size: buf.length,
      sha256,
      isBinary: isBin,
      buffer: buf,
      entryFile,
    });

    completedSteps += 1;
    if (opts.onProgress) {
      await opts.onProgress(completedSteps, totalSteps, `Read ${cf.relPath} (${i + 1}/${collected.length})`);
    }
  }

  if (prepared.length === 0) {
    return {
      files: [],
      skipped,
      errorResult: {
        isError: true,
        content: [{
          type: 'text',
          text: `ERROR: 所有文件都被跳过。\n${formatSkipped(skipped)}`,
        }],
      },
    };
  }

  return { files: prepared, skipped, flatteningWarning };
}
