import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type { ServerConfig } from '../config.js';
import { parseEntryRef, isTrustedEntryOrigin, EntryRefError, type EntryRefConfig } from '../lib/entryRef.js';
// contract: G11-C6 — rely solely on backend ?purify=true (duplicate client purify.ts removed)
import type {
  EntryAuditEvent,
  EntryOrigin,
  EntryRawResponse,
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
  include_audit: z.boolean().optional(),
});

const MAX_SINGLE_FULL = 200 * 1024;
const MAX_TOTAL_FULL = 32 * 1024;
const SNIPPET_LEN = 2000;

interface OutputFile {
  filename: string;
  path: string | null;
  is_binary: boolean;
  size: number;
  content: string | null;
}

interface GetEntryOutput {
  slug: string;
  summary: string;
  tags: string[];
  files: OutputFile[];
  team: { slug: string; name: string } | null;
  teams: Array<{ slug: string; name: string }>;
  warning: string | null;
  origin?: {
    created_by: string;
    updated_by: string;
    declared_context: Record<string, unknown> | null;
    raw?: EntryOrigin | OriginSummary | null;
  };
  audit_events?: EntryAuditEvent[];
}

function toOutputFile(f: RawFileItem, snippet: boolean): OutputFile {
  let content: string | null = null;
  if (!f.is_binary && f.content) {
    content = snippet ? f.content.slice(0, SNIPPET_LEN) : f.content;
  }
  return {
    filename: f.filename,
    path: f.path,
    is_binary: f.is_binary,
    size: f.size,
    content,
  };
}

function buildOutput(raw: EntryRawResponse, file?: string): GetEntryOutput {
  const base = {
    slug: raw.slug,
    summary: raw.summary,
    tags: raw.tags,
    team: raw.team ?? (raw.teams?.[0] ?? null),
    teams: raw.teams ?? (raw.team ? [raw.team] : []),
    warning: null as string | null,
  };

  const canonicalFilePath = (f: RawFileItem): string => {
    if (!f.path) return f.filename;
    const cleaned = f.path.trim().replace(/\\/g, '/').replace(/^(?:\.\/|\/)+/, '').replace(/\/+$/, '');
    if (!cleaned) return f.filename;
    if (cleaned === f.filename || cleaned.endsWith('/' + f.filename)) {
      return cleaned;
    }
    return `${cleaned}/${f.filename}`;
  };

  if (file) {
    const normalizedQuery = file.trim().replace(/\\/g, '/').replace(/^(?:\.\/|\/)+/, '').replace(/\/+$/, '');
    // First pass: exact canonical relative path match (handles same-basename files in different dirs)
    let matches = raw.files.filter(f => canonicalFilePath(f) === normalizedQuery);
    // Second pass: filename-only fallback when query has no directory separator
    if (matches.length === 0) {
      matches = raw.files.filter(f => f.filename === normalizedQuery);
    }
    if (matches.length === 0) {
      const names = raw.files.map(canonicalFilePath);
      throw new Error(`未找到文件 ${file}。可用文件：${names.join(', ')}`);
    }
    if (matches.length > 1) {
      const names = matches.map(canonicalFilePath);
      throw new Error(`文件 ${file} 匹配多个文件（${names.join(', ')}），请提供更精确的 path/filename`);
    }
    return {
      ...base,
      files: [toOutputFile(matches[0], false)],
    };
  }

  if (raw.files.length === 0) {
    return { ...base, files: [], warning: 'entry 没有文件' };
  }

  if (raw.files.length === 1) {
    const f = raw.files[0];
    const output = toOutputFile(f, false);
    if (!f.is_binary && f.content && f.content.length > MAX_SINGLE_FULL) {
      return { ...base, files: [output], warning: '文件较大（>200KB），内容已完整返回' };
    }
    return { ...base, files: [output] };
  }

  const totalSize = raw.files.reduce((sum, f) => sum + f.size, 0);
  if (totalSize <= MAX_TOTAL_FULL) {
    return { ...base, files: raw.files.map(f => toOutputFile(f, false)) };
  }

  return {
    ...base,
    files: raw.files.map(f => toOutputFile(f, true)),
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
    description: 'Get details of a Recteon entry from a page/raw/share URL or bare slug.',
    inputSchema: {
      type: 'object',
      properties: {
        ref: {
          type: 'string',
          description: 'Recteon page URL, raw URL, share URL, or bare slug',
        },
        file: {
          type: 'string',
          description: 'Fetch a single file by filename or path/filename',
        },
        include_audit: {
          type: 'boolean',
          description: 'When true, include origin provenance and entry audit_events timeline (authenticated owners/members only).',
        },
      },
      required: ['ref'],
    },
    handler: async (args: unknown, ctx: SessionContext): Promise<ToolResult> => {
      try {
        const { ref, file, include_audit } = schema.parse(args);
        const parsed = parseEntryRef(ref, effectiveConfig);

        let raw: EntryRawResponse;
        let detailOrigin: EntryOrigin | OriginSummary | null | undefined;
        let auditEvents: EntryAuditEvent[] | undefined;

        const trusted = isTrustedEntryOrigin(parsed, effectiveConfig);
        if (trusted && !parsed.shareToken) {
          // Trusted instance (bare slug, internal recteonUrl, or configured publicUrl) without share token:
          // authenticate via internal client base URL and fetch provenance/audit metadata.
          raw = await client.fetchEntryRawAuthenticated(parsed.slug, ctx.userToken);
          if (typeof client.getEntry === 'function') {
            try {
              const detail = await client.getEntry(
                parsed.slug,
                ctx.userToken,
                include_audit ? { includeAudit: true } : undefined,
              );
              detailOrigin = detail?.origin;
              if (include_audit && Array.isArray(detail?.audit_events)) {
                auditEvents = detail.audit_events;
              }
            } catch {
              // Stay backward-compatible when detail endpoint is unmocked or unavailable.
            }
          }
        } else if (trusted && parsed.shareToken) {
          // Trusted instance with explicit ?share= token: preserve share semantics without forwarding Bearer
          // credentials (avoids anti-enumeration conflict on team share links) while routing via internal client URL.
          raw = await client.fetchEntryRaw(client.getBaseUrl(), parsed.slug, {
            shareToken: parsed.shareToken,
          });
        } else {
          // Cross-instance / untrusted origin: never forward user credentials.
          raw = await client.fetchEntryRaw(parsed.host, parsed.slug, {
            shareToken: parsed.shareToken,
          });
        }

        const output = buildOutput(raw, file);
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
