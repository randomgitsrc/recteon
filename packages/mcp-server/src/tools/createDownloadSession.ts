import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type {
  DownloadSessionCreatedResponse,
  RawFileItem,
  SessionContext,
  ToolDefinition,
  ToolResult,
} from '../types.js';
import { translateError } from './utils.js';

const schema = z.object({
  slug: z.string().min(1),
  files: z.array(z.string().min(1)).optional(),
  ttl_seconds: z.number().int().min(60).max(3600).optional(),
  max_requests: z.number().int().min(1).max(200).optional(),
});

function canonicalizePath(f: RawFileItem): string {
  if (!f.path) return f.filename;
  const cleaned = f.path.trim().replace(/\\/g, '/').replace(/^(?:\.\/|\/)+/, '').replace(/\/+$/, '');
  if (!cleaned) return f.filename;
  if (cleaned === f.filename || cleaned.endsWith('/' + f.filename)) {
    return cleaned;
  }
  return `${cleaned}/${f.filename}`;
}

function buildFileDownloadUrl(template: string, fileId: number): string {
  return template.replace('{file_id}', encodeURIComponent(String(fileId)));
}

export function formatDownloadSessionBlock(
  session: DownloadSessionCreatedResponse,
  matchedFiles: RawFileItem[],
): string {
  const lines: string[] = [
    `Download Session (short-lived, single-entry, read-only):`,
    `Session ID: ${session.session_id}`,
    `Download Token: ${session.download_token}`,
    `Expires At: ${session.expires_at}`,
    `Max Requests: ${session.max_requests}`,
    `Archive ZIP URL: ${session.archive_download_url}`,
  ];

  if (matchedFiles.length > 0) {
    lines.push(``, `Files:`);
    for (const f of matchedFiles) {
      const label = canonicalizePath(f);
      const shaPart = f.sha256 ? `, sha256: ${f.sha256}` : '';
      const fileUrl = buildFileDownloadUrl(session.file_download_url_template, f.id);
      const outName = f.filename.replace(/["\\$`]/g, '_');
      lines.push(`  - ${label} (${f.size} B${shaPart})`);
      lines.push(`    URL: ${fileUrl}`);
      lines.push(`    curl -fsSL -H "Authorization: Bearer ${session.download_token}" "${fileUrl}" -o "${outName}"`);
    }
  } else {
    lines.push(`File Download URL Template: ${session.file_download_url_template}`);
  }

  lines.push(
    ``,
    `Archive Example (zero-dependency curl):`,
    `curl -fsSL -H "Authorization: Bearer ${session.download_token}" "${session.archive_download_url}" -o "${session.entry_slug}.zip"`,
    `SECURITY: Never print or leak the plaintext Download Token in user-facing chat messages or reports.`,
  );

  return lines.join('\n');
}

// contract: G15-C3
export const createDownloadSessionTool = (client: RecteonClient, publicUrl: string): ToolDefinition => ({
  name: 'create_download_session',
  description: `Issue a short-lived, single-entry, read-only download session for an existing Recteon entry.

Use this when a remote agent needs to download binary files or a ZIP archive from a private/team entry without exposing long-lived API keys or cookies.

SECURITY:
- Requires read access to the target entry.
- Fetch raw bytes using Authorization: Bearer <download_token> against the returned per-file URLs or archive ZIP URL.
- NEVER print or disclose the plaintext download_token in user-facing chat messages or reports.`,
  inputSchema: {
    type: 'object',
    properties: {
      slug: {
        type: 'string',
        description: 'Target existing entry slug (must be accessible by you).',
      },
      files: {
        type: 'array',
        items: { type: 'string' },
        description: 'Optional list of filenames or relative paths to generate ready-to-run download URLs and curl commands for.',
      },
      ttl_seconds: {
        type: 'number',
        description: 'Optional session lifetime in seconds (60-3600, default 900).',
      },
      max_requests: {
        type: 'number',
        description: 'Optional maximum download requests allowed for this session (1-200, default 20).',
      },
    },
    required: ['slug'],
  },
  handler: async (args: unknown, ctx: SessionContext): Promise<ToolResult> => {
    try {
      const params = schema.parse(args);
      const session = await client.createDownloadSession(
        params.slug,
        {
          ...(params.ttl_seconds !== undefined ? { ttl_seconds: params.ttl_seconds } : {}),
          ...(params.max_requests !== undefined ? { max_requests: params.max_requests } : {}),
        },
        ctx.userToken,
        'create_download_session',
      );

      let matchedFiles: RawFileItem[] = [];
      if (typeof client.fetchEntryRawAuthenticated === 'function') {
        try {
          const manifest = await client.fetchEntryRawAuthenticated(params.slug, ctx.userToken, {
            metadataOnly: true,
          });
          const allFiles = Array.isArray(manifest?.files) ? manifest.files : [];
          if (params.files && params.files.length > 0) {
            const wanted = params.files.map((item) =>
              item.trim().replace(/\\/g, '/').replace(/^(?:\.\/|\/)+/, '').replace(/\/+$/, ''),
            );
            matchedFiles = allFiles.filter((f) => {
              const canon = canonicalizePath(f);
              return wanted.includes(canon) || wanted.includes(f.filename);
            });
          } else {
            matchedFiles = allFiles;
          }
        } catch {
          // Graceful fallback: still return token, URL template, and archive URL.
        }
      }

      const fileEntries = matchedFiles.map((f) => ({
        id: f.id,
        filename: f.filename,
        path: f.path,
        size: f.size,
        sha256: f.sha256 ?? null,
        download_url: buildFileDownloadUrl(session.file_download_url_template, f.id),
        curl: `curl -fsSL -H "Authorization: Bearer ${session.download_token}" "${buildFileDownloadUrl(session.file_download_url_template, f.id)}" -o "${f.filename.replace(/["\\$`]/g, '_')}"`,
      }));

      const text = [
        `✓ Download session created for entry "${session.entry_slug}"`,
        ``,
        `Entry URL: ${publicUrl.replace(/\/$/, '')}/${session.entry_slug}`,
        formatDownloadSessionBlock(session, matchedFiles),
      ].join('\n');

      return {
        content: [{ type: 'text', text }],
        structuredContent: {
          session_id: session.session_id,
          entry_slug: session.entry_slug,
          token_prefix: session.token_prefix,
          download_token: session.download_token,
          expires_at: session.expires_at,
          max_requests: session.max_requests,
          file_download_url_template: session.file_download_url_template,
          archive_download_url: session.archive_download_url,
          files: fileEntries,
        },
      };
    } catch (error) {
      return translateError(error, 'create download session');
    }
  },
});
