import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type { ServerConfig } from '../config.js';
import { parseEntryRef, isTrustedEntryOrigin, EntryRefError, type EntryRefConfig } from '../lib/entryRef.js';
// contract: G11-C6 — rely solely on backend ?purify=true (duplicate client purify.ts removed)
// contract: G15-C1, G15-C2, G15-C3
import type {
  EntryAuditEvent,
  EntryOrigin,
  EntryRawResponse,
  ListRevisionsResponse,
  OriginSummary,
  RawFileItem,
  SessionContext,
  ToolDefinition,
  ToolResult,
} from '../types.js';
import { RecteonApiError } from '../types.js';
import { formatOriginLabel, translateError } from './utils.js';

const schema = z.object({
  ref: z.string().min(1),
  file: z.string().optional(),
  mode: z.enum(['auto', 'manifest', 'preview']).optional().default('auto'),
  start_line: z.number().int().min(1).optional(),
  end_line: z.number().int().min(1).optional(),
  include_audit: z.boolean().optional(),
  version: z.number().int().min(1).optional(),
  include_history: z.boolean().optional(),
}).superRefine((val, ctx) => {
  if (val.start_line !== undefined && val.end_line !== undefined && val.end_line < val.start_line) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ['end_line'],
      message: 'end_line must be greater than or equal to start_line',
    });
  }
});

const MAX_SINGLE_FULL = 200 * 1024;
const MAX_TOTAL_FULL = 32 * 1024;
const SNIPPET_LEN = 2000;
const LARGE_ENTRY_FILE_COUNT = 5;
const LARGE_ENTRY_TOTAL_BYTES = 500_000;

interface OutputFile {
  filename: string;
  path: string | null;
  is_binary: boolean;
  is_primary?: boolean;
  size: number;
  line_count?: number | null;
  sha256: string | null;
  content: string | null;
  total_lines?: number;
  returned_range?: string;
  truncated?: boolean;
  next_start_line?: number | null;
  download_url?: string;
  download_note?: string;
}

interface DeliveryContext {
  publicBase: string;
  slug: string;
  shareToken?: string;
  authRequired: boolean;
  visibility?: 'public' | 'private';
  primaryFile?: string | null;
  fileIdByCanonicalPath: Map<string, number>;
  resolvedVersion?: number | null;
  isHistorical?: boolean;
}

interface GetEntryOutput {
  slug: string;
  summary: string;
  tags: string[];
  mode?: 'manifest' | 'preview' | 'file';
  file_count: number;
  text_file_count: number;
  binary_file_count: number;
  total_size_bytes: number;
  files: OutputFile[];
  team: { slug: string; name: string } | null;
  teams: Array<{ slug: string; name: string }>;
  warning: string | null;
  view_url?: string;
  raw_url?: string;
  zip_url?: string;
  primary_file?: string | null;
  visibility?: 'public' | 'private';
  auth_required?: boolean;
  entry_uid?: string | null;
  head_version?: number;
  resolved_version?: number | null;
  is_historical?: boolean;
  audience_generation?: number;
  team_history_start_version?: number;
  pinned_url?: string | null;
  history?: ListRevisionsResponse;
  origin?: {
    created_by: string;
    updated_by: string;
    declared_context: Record<string, unknown> | null;
    raw?: EntryOrigin | OriginSummary | null;
  };
  audit_events?: EntryAuditEvent[];
}

function canonicalizePath(filename: string, rawPath?: string | null): string {
  if (!rawPath) return filename;
  const cleaned = rawPath.trim().replace(/\\/g, '/').replace(/^(?:\.\/|\/)+/, '').replace(/\/+$/, '');
  if (!cleaned) return filename;
  if (cleaned === filename || cleaned.endsWith('/' + filename)) {
    return cleaned;
  }
  return `${cleaned}/${filename}`;
}

function computeStats(raw: EntryRawResponse) {
  const fileCount = typeof raw.file_count === 'number' ? raw.file_count : raw.files.length;
  const totalSizeBytes = typeof raw.total_size_bytes === 'number'
    ? raw.total_size_bytes
    : raw.files.reduce((sum, f) => sum + (f.size || 0), 0);
  const binaryFileCount = raw.files.filter((f) => f.is_binary).length;
  const textFileCount = raw.files.length - binaryFileCount;
  return {
    file_count: fileCount,
    text_file_count: textFileCount,
    binary_file_count: binaryFileCount,
    total_size_bytes: totalSizeBytes,
  };
}

function isLargeEntry(raw: EntryRawResponse): boolean {
  const stats = computeStats(raw);
  return stats.file_count > LARGE_ENTRY_FILE_COUNT || stats.total_size_bytes > LARGE_ENTRY_TOTAL_BYTES;
}

function sliceLines(
  content: string,
  startLine?: number,
  endLine?: number,
): {
  content: string;
  total_lines: number;
  returned_range: string;
  truncated: boolean;
  next_start_line: number | null;
} {
  const lines = content.split(/\r?\n/);
  const totalLines = lines.length;
  const start = Math.max(1, startLine ?? 1);
  const end = Math.min(totalLines, endLine ?? totalLines);

  if (start > totalLines) {
    return {
      content: '',
      total_lines: totalLines,
      returned_range: `${start}-${start - 1}`,
      truncated: false,
      next_start_line: null,
    };
  }

  const sliced = lines.slice(start - 1, end).join('\n');
  const truncated = end < totalLines;
  return {
    content: sliced,
    total_lines: totalLines,
    returned_range: `${start}-${end}`,
    truncated,
    next_start_line: truncated ? end + 1 : null,
  };
}

function toOutputFile(
  f: RawFileItem,
  opts: { snippet: boolean; omitContent?: boolean; startLine?: number; endLine?: number },
  delivery?: DeliveryContext,
): OutputFile {
  let content: string | null = null;
  let sliceMeta: Pick<OutputFile, 'total_lines' | 'returned_range' | 'truncated' | 'next_start_line'> = {};

  if (!opts.omitContent && !f.is_binary && f.content !== null && f.content !== undefined) {
    if (opts.startLine !== undefined || opts.endLine !== undefined) {
      const sliced = sliceLines(f.content, opts.startLine, opts.endLine);
      content = sliced.content;
      sliceMeta = {
        total_lines: sliced.total_lines,
        returned_range: sliced.returned_range,
        truncated: sliced.truncated,
        next_start_line: sliced.next_start_line,
      };
    } else if (opts.snippet && f.content.length > SNIPPET_LEN) {
      const fullLines = f.content.split(/\r?\n/).length;
      content = f.content.slice(0, SNIPPET_LEN);
      const returnedLines = content.split(/\r?\n/).length;
      sliceMeta = {
        total_lines: fullLines,
        returned_range: `1-${returnedLines}`,
        truncated: true,
        next_start_line: Math.min(fullLines, returnedLines + 1),
      };
    } else {
      content = opts.snippet ? f.content.slice(0, SNIPPET_LEN) : f.content;
    }
  }

  const out: OutputFile = {
    filename: f.filename,
    path: f.path,
    is_binary: f.is_binary,
    ...(f.is_primary !== undefined ? { is_primary: f.is_primary } : {}),
    size: f.size,
    ...(f.line_count !== undefined && f.line_count !== null ? { line_count: f.line_count } : {}),
    sha256: f.sha256 ?? null,
    content,
    ...sliceMeta,
  };

  if (delivery) {
    const shareQs = delivery.shareToken ? `?share=${encodeURIComponent(delivery.shareToken)}` : '';
    const canon = canonicalizePath(f.filename, f.path);
    const fileId =
      delivery.fileIdByCanonicalPath.get(canon) ??
      (typeof f.id === 'number' ? f.id : undefined);
    const zipUrl = `${delivery.publicBase}/api/v1/entries/${delivery.slug}/download${shareQs}`;
    if (fileId !== undefined) {
      out.download_url = `${delivery.publicBase}/api/v1/entries/${delivery.slug}/files/${fileId}/content${shareQs}`;
    } else if (f.is_binary) {
      out.download_url = zipUrl;
    }
    if (f.is_binary) {
      out.download_note = delivery.authRequired
        ? `Binary bytes omitted from text context (private/team entry). Call create_download_session(slug="${delivery.slug}", files=["${canon}"]) to obtain a short-lived read-only dl_ token and ready-to-run curl command (do not fetch raw /content URLs without Authorization).`
        : 'Binary bytes omitted from text context; fetch raw bytes via download_url or zip_url (or call create_download_session for a scoped token).';
    }
  }
  return out;
}

function buildOutput(
  raw: EntryRawResponse,
  opts: {
    file?: string;
    effectiveMode: 'manifest' | 'preview' | 'file';
    startLine?: number;
    endLine?: number;
  },
  delivery?: DeliveryContext,
): GetEntryOutput {
  const shareQs = delivery?.shareToken ? `?share=${encodeURIComponent(delivery.shareToken)}` : '';
  const stats = computeStats(raw);
  const deliveryFields = delivery
    ? {
        view_url: `${delivery.publicBase}/${raw.slug}${shareQs}`,
        raw_url: `${delivery.publicBase}/api/v1/entries/${raw.slug}/raw${shareQs}`,
        zip_url: `${delivery.publicBase}/api/v1/entries/${raw.slug}/download${shareQs}`,
        ...(delivery.primaryFile !== undefined ? { primary_file: delivery.primaryFile } : {}),
        ...(delivery.visibility !== undefined ? { visibility: delivery.visibility } : {}),
        auth_required: delivery.authRequired,
      }
    : {};
  const base = {
    slug: raw.slug,
    summary: raw.summary,
    tags: raw.tags,
    mode: opts.effectiveMode,
    ...stats,
    team: raw.team ?? (raw.teams?.[0] ?? null),
    teams: raw.teams ?? (raw.team ? [raw.team] : []),
    warning: null as string | null,
    ...deliveryFields,
  };

  const canonicalFilePath = (f: RawFileItem): string => canonicalizePath(f.filename, f.path);

  if (opts.file) {
    const normalizedQuery = opts.file.trim().replace(/\\/g, '/').replace(/^(?:\.\/|\/)+/, '').replace(/\/+$/, '');
    let matches = raw.files.filter((f) => canonicalFilePath(f) === normalizedQuery);
    if (matches.length === 0) {
      matches = raw.files.filter((f) => f.filename === normalizedQuery);
    }
    if (matches.length === 0) {
      const names = raw.files.map(canonicalFilePath);
      throw new Error(`未找到文件 ${opts.file}。可用文件：${names.join(', ')}`);
    }
    if (matches.length > 1) {
      const names = matches.map(canonicalFilePath);
      throw new Error(`文件 ${opts.file} 匹配多个文件（${names.join(', ')}），请提供更精确的 path/filename`);
    }
    return {
      ...base,
      files: [toOutputFile(matches[0], { snippet: false, startLine: opts.startLine, endLine: opts.endLine }, delivery)],
    };
  }

  if (raw.files.length === 0) {
    return { ...base, files: [], warning: 'entry 没有文件' };
  }

  if (opts.effectiveMode === 'manifest') {
    return {
      ...base,
      files: raw.files.map((f) => toOutputFile(f, { snippet: false, omitContent: true }, delivery)),
      warning: `已以 manifest 模式返回文件清单（共 ${stats.file_count} 个文件，${stats.total_size_bytes} 字节）。可用 file=（及可选 start_line/end_line）读取单个文本文件，或用 create_download_session 下载二进制/ZIP。`,
    };
  }

  if (raw.files.length === 1) {
    const f = raw.files[0];
    const output = toOutputFile(f, { snippet: false }, delivery);
    if (!f.is_binary && f.content && f.content.length > MAX_SINGLE_FULL) {
      return { ...base, files: [output], warning: '文件较大（>200KB），内容已完整返回' };
    }
    return { ...base, files: [output] };
  }

  const totalSize = raw.files.reduce((sum, f) => sum + f.size, 0);
  if (totalSize <= MAX_TOTAL_FULL) {
    return { ...base, files: raw.files.map((f) => toOutputFile(f, { snippet: false }, delivery)) };
  }

  return {
    ...base,
    files: raw.files.map((f) => toOutputFile(f, { snippet: true }, delivery)),
    warning: '多文件总量超过 32KB，已截断为片段。可用 file= 取单个文件全量内容。',
  };
}

export const getEntryTool = (
  client: RecteonClient,
  config?: Partial<Pick<ServerConfig, 'recteonUrl' | 'publicUrl'>>,
): ToolDefinition => {
  const effectiveConfig: EntryRefConfig = {
    recteonUrl: config?.recteonUrl ?? client.getBaseUrl(),
    publicUrl: config?.publicUrl,
  };
  return {
    name: 'get_entry',
    description: 'Get details of a Recteon entry from a page/raw/share/pinned (/r/{entry_uid}/{n}) URL or bare slug. Supports progressive consumption (mode: auto/manifest/preview), single-file line slicing (start_line/end_line), pinned version reads (version), and optional revision history (include_history).',
    inputSchema: {
      type: 'object',
      properties: {
        ref: {
          type: 'string',
          description: 'Recteon page URL, raw URL, share URL, pinned revision URL (/r/{entry_uid}/{n}), or bare slug',
        },
        file: {
          type: 'string',
          description: 'Fetch a single file by filename or path/filename',
        },
        mode: {
          type: 'string',
          enum: ['auto', 'manifest', 'preview'],
          description: 'Listing mode when file is omitted: "auto" (default: manifest for large entries with >5 files or >500KB, preview otherwise), "manifest" (metadata only, zero content snippets), or "preview" (compact snippets).',
        },
        start_line: {
          type: 'number',
          description: 'Optional 1-indexed inclusive start line when file is specified.',
        },
        end_line: {
          type: 'number',
          description: 'Optional 1-indexed inclusive end line when file is specified.',
        },
        include_audit: {
          type: 'boolean',
          description: 'When true, include origin provenance and entry audit_events timeline (authenticated owners/members only).',
        },
        version: {
          type: 'number',
          description: 'Optional 1-indexed revision version to read (passed as ?v={version}). Overrides version in URL query if both are provided.',
        },
        include_history: {
          type: 'boolean',
          description: 'When true, include revision history summary from GET /api/v1/entries/{slug}/revisions (authenticated owners/members only).',
        },
      },
      required: ['ref'],
    },
    handler: async (args: unknown, ctx: SessionContext): Promise<ToolResult> => {
      try {
        const { ref, file, mode, start_line, end_line, include_audit, version, include_history } = schema.parse(args);
        const parsed = parseEntryRef(ref, effectiveConfig);
        const requestedVersion = version ?? parsed.version;

        let raw: EntryRawResponse;
        let effectiveMode: 'manifest' | 'preview' | 'file' = file ? 'file' : (mode === 'manifest' ? 'manifest' : 'preview');
        let detailOrigin: EntryOrigin | OriginSummary | null | undefined;
        let auditEvents: EntryAuditEvent[] | undefined;
        let detailIsPublic: boolean | undefined;
        let primaryFile: string | null | undefined;
        let entryUid: string | null | undefined;
        let headVersion: number | undefined;
        let resolvedVersion: number | null | undefined;
        let isHistorical: boolean | undefined;
        let audienceGeneration: number | undefined;
        let teamHistoryStartVersion: number | undefined;
        let pinnedUrl: string | null | undefined;
        let history: ListRevisionsResponse | undefined;
        let resolvedSlug = parsed.slug;
        const fileIdByCanonicalPath = new Map<string, number>();

        const applyVersionMeta = (obj: {
          entry_uid?: string | null;
          head_version?: number;
          resolved_version?: number | null;
          is_historical?: boolean;
          audience_generation?: number;
          team_history_start_version?: number;
          pinned_url?: string | null;
        }) => {
          if (obj.entry_uid !== undefined && entryUid === undefined) entryUid = obj.entry_uid;
          if (obj.head_version !== undefined && headVersion === undefined) headVersion = obj.head_version;
          if (obj.resolved_version !== undefined && resolvedVersion === undefined) resolvedVersion = obj.resolved_version;
          if (obj.is_historical !== undefined && isHistorical === undefined) isHistorical = obj.is_historical;
          if (obj.audience_generation !== undefined && audienceGeneration === undefined) audienceGeneration = obj.audience_generation;
          if (obj.team_history_start_version !== undefined && teamHistoryStartVersion === undefined) {
            teamHistoryStartVersion = obj.team_history_start_version;
          }
          if (obj.pinned_url !== undefined && pinnedUrl === undefined) pinnedUrl = obj.pinned_url;
        };

        const applyDetail = (detail: Awaited<ReturnType<RecteonClient['getEntry']>> | null | undefined) => {
          if (!detail) return;
          detailOrigin = detail.origin;
          if (typeof detail.is_public === 'boolean') {
            detailIsPublic = detail.is_public;
          }
          applyVersionMeta(detail);
          if (Array.isArray(detail.files)) {
            for (const df of detail.files) {
              const canon = canonicalizePath(df.filename, df.path);
              if (typeof df.id === 'number') {
                fileIdByCanonicalPath.set(canon, df.id);
              }
              if ((df as { is_primary?: boolean }).is_primary && primaryFile === undefined) {
                primaryFile = canon;
              }
            }
          }
          if (include_audit && Array.isArray(detail.audit_events)) {
            auditEvents = detail.audit_events;
          }
        };

        const applyRawMetadata = (r: EntryRawResponse) => {
          if (r.origin !== undefined && detailOrigin === undefined) {
            detailOrigin = r.origin;
          }
          if (typeof r.is_public === 'boolean' && detailIsPublic === undefined) {
            detailIsPublic = r.is_public;
          }
          if (r.primary_file !== undefined && primaryFile === undefined) {
            primaryFile = r.primary_file;
          }
          applyVersionMeta(r);
          if (Array.isArray(r.files)) {
            for (const rf of r.files) {
              const canon = canonicalizePath(rf.filename, rf.path);
              if (typeof rf.id === 'number' && !fileIdByCanonicalPath.has(canon)) {
                fileIdByCanonicalPath.set(canon, rf.id);
              }
              if (rf.is_primary && primaryFile === undefined) {
                primaryFile = canon;
              }
            }
          }
        };

        const trusted = isTrustedEntryOrigin(parsed, effectiveConfig);

        // If ref is a pinned link /r/{entry_uid}/{n}, resolve it first to obtain slug + version snapshot metadata.
        if (parsed.entryUid && parsed.version !== undefined) {
          const pinned = await client.resolvePinnedRevision(parsed.entryUid, parsed.version, {
            host: trusted ? client.getBaseUrl() : parsed.host,
            userToken: trusted && !parsed.shareToken ? ctx.userToken : undefined,
            shareToken: parsed.shareToken,
          });
          applyDetail(pinned);
          resolvedSlug = pinned.slug;
          if (resolvedVersion === undefined) resolvedVersion = parsed.version;
          if (entryUid === undefined) entryUid = parsed.entryUid;
        }

        const versionOpt = requestedVersion !== undefined ? { version: requestedVersion } : {};

        if (trusted && !parsed.shareToken) {
          const wantMetadataOnly = !file && (mode === 'manifest' || mode === 'auto');
          const detailPromise = (include_audit && typeof client.getEntry === 'function')
            ? client.getEntry(resolvedSlug, ctx.userToken, { includeAudit: true, ...versionOpt }).catch(() => null)
            : Promise.resolve(null);

          const [firstRaw, detailResult] = await Promise.all([
            client.fetchEntryRawAuthenticated(resolvedSlug, ctx.userToken, {
              ...(file ? { file } : {}),
              ...(wantMetadataOnly ? { metadataOnly: true } : {}),
              ...versionOpt,
            }),
            detailPromise,
          ]);
          raw = firstRaw;
          applyDetail(detailResult);

          if (!file && mode === 'auto') {
            if (isLargeEntry(raw)) {
              effectiveMode = 'manifest';
            } else {
              effectiveMode = 'preview';
              const needsContent = raw.files.some((f) => !f.is_binary && (f.content === null || f.content === undefined));
              if (needsContent) {
                raw = await client.fetchEntryRawAuthenticated(resolvedSlug, ctx.userToken, {
                  ...versionOpt,
                });
              }
            }
          }

          applyRawMetadata(raw);

          // Avoid redundant serial GET /api/v1/entries/{slug} when /raw already provided metadata.
          // Only fall back when include_audit was false and /raw lacked visibility/origin fields.
          const rawHadMetadata = raw.is_public !== undefined || raw.origin !== undefined || raw.file_count !== undefined;
          if (!include_audit && !rawHadMetadata && typeof client.getEntry === 'function') {
            try {
              const detail = await client.getEntry(resolvedSlug, ctx.userToken, versionOpt);
              applyDetail(detail);
            } catch {
              // Stay backward-compatible when detail endpoint is unmocked or unavailable.
            }
          }

          if (include_history && typeof client.listRevisions === 'function') {
            try {
              history = await client.listRevisions(resolvedSlug, ctx.userToken);
              applyVersionMeta(history);
            } catch {
              // History may be hidden for unauthorized/public-only callers; omit gracefully.
            }
          }
        } else if (trusted && parsed.shareToken) {
          const wantMetadataOnly = !file && (mode === 'manifest' || mode === 'auto');
          raw = await client.fetchEntryRaw(client.getBaseUrl(), resolvedSlug, {
            shareToken: parsed.shareToken,
            ...(file ? { file } : {}),
            ...(wantMetadataOnly ? { metadataOnly: true } : {}),
            ...versionOpt,
          });
          if (!file && mode === 'auto') {
            if (isLargeEntry(raw)) {
              effectiveMode = 'manifest';
            } else {
              effectiveMode = 'preview';
              const needsContent = raw.files.some((f) => !f.is_binary && (f.content === null || f.content === undefined));
              if (needsContent) {
                raw = await client.fetchEntryRaw(client.getBaseUrl(), resolvedSlug, {
                  shareToken: parsed.shareToken,
                  ...versionOpt,
                });
              }
            }
          }
          applyRawMetadata(raw);
        } else {
          // Cross-instance / untrusted origin: never forward user credentials.
          const wantMetadataOnly = !file && (mode === 'manifest' || mode === 'auto');
          raw = await client.fetchEntryRaw(parsed.host, resolvedSlug, {
            shareToken: parsed.shareToken,
            ...(file ? { file } : {}),
            ...(wantMetadataOnly ? { metadataOnly: true } : {}),
            ...versionOpt,
          });
          if (!file && mode === 'auto') {
            if (isLargeEntry(raw)) {
              effectiveMode = 'manifest';
            } else {
              effectiveMode = 'preview';
              const needsContent = raw.files.some((f) => !f.is_binary && (f.content === null || f.content === undefined));
              if (needsContent) {
                raw = await client.fetchEntryRaw(parsed.host, resolvedSlug, {
                  shareToken: parsed.shareToken,
                  ...versionOpt,
                });
              }
            }
          }
          applyRawMetadata(raw);
        }

        const publicBase = (
          trusted
            ? (effectiveConfig.publicUrl || effectiveConfig.recteonUrl)
            : parsed.host
        ).replace(/\/+$/, '');
        const hasTeam = Boolean(raw.team || (raw.teams && raw.teams.length > 0));
        const inferredVisibility: 'public' | 'private' | undefined =
          detailIsPublic !== undefined
            ? (detailIsPublic ? 'public' : 'private')
            : (hasTeam ? 'private' : undefined);
        const authRequired = Boolean(
          trusted && !parsed.shareToken && (detailIsPublic === false || hasTeam),
        );

        const delivery: DeliveryContext = {
          publicBase,
          slug: raw.slug,
          shareToken: parsed.shareToken,
          authRequired,
          visibility: inferredVisibility,
          primaryFile,
          fileIdByCanonicalPath,
          resolvedVersion,
          isHistorical,
        };
        const output = buildOutput(
          raw,
          { file, effectiveMode, startLine: start_line, endLine: end_line },
          delivery,
        );

        if (entryUid !== undefined) output.entry_uid = entryUid;
        if (headVersion !== undefined) output.head_version = headVersion;
        if (resolvedVersion !== undefined) output.resolved_version = resolvedVersion;
        if (isHistorical !== undefined) output.is_historical = isHistorical;
        if (audienceGeneration !== undefined) output.audience_generation = audienceGeneration;
        if (teamHistoryStartVersion !== undefined) output.team_history_start_version = teamHistoryStartVersion;
        if (pinnedUrl !== undefined) {
          output.pinned_url = pinnedUrl;
        } else if (entryUid && resolvedVersion && resolvedVersion >= 1) {
          output.pinned_url = `/r/${entryUid}/${resolvedVersion}`;
        }
        if (history !== undefined) {
          output.history = history;
        }

        if (detailOrigin !== undefined || include_audit) {
          const isFullOrigin = (o: EntryOrigin | OriginSummary | null | undefined): o is EntryOrigin =>
            Boolean(o && 'created_by' in o);
          const fullOrigin = isFullOrigin(detailOrigin) ? detailOrigin : undefined;
          const summaryOrigin = detailOrigin && !isFullOrigin(detailOrigin) ? detailOrigin : undefined;
          output.origin = {
            created_by: formatOriginLabel(fullOrigin?.created_by ?? summaryOrigin),
            updated_by: formatOriginLabel(fullOrigin?.updated_by ?? (
              summaryOrigin?.updated_by_display_label || summaryOrigin?.updated_by_agent_key
                ? {
                    display_label: summaryOrigin.updated_by_display_label,
                    agent_key: summaryOrigin.updated_by_agent_key,
                  }
                : summaryOrigin
            )),
            declared_context: fullOrigin?.declared_context ?? null,
          };
          if (include_audit) {
            output.audit_events = auditEvents ?? [];
          }
        }

        return {
          content: [{
            type: 'text',
            text: JSON.stringify(output, null, 2),
          }],
        };
      } catch (error) {
        if (error instanceof RecteonApiError && error.status === 404) {
          return {
            content: [{
              type: 'text',
              text: '无法读取：该 entry 为私有（需要分享链接）或 slug 不存在',
            }],
            isError: true,
          };
        }
        if (error instanceof EntryRefError) {
          return {
            content: [{ type: 'text', text: error.message }],
            isError: true,
          };
        }
        return translateError(error, 'get entry');
      }
    },
  };
};
