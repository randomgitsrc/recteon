import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type { SessionContext, ToolDefinition, ToolResult, UploadSessionCreatedResponse } from '../types.js';
import { translateError } from './utils.js';

const schema = z.object({
  slug: z.string().min(1),
  ttl_seconds: z.number().int().min(60).max(1800).optional(),
  max_requests: z.number().int().min(1).max(30).optional(),
});

export function formatUploadSessionBlock(
  session: UploadSessionCreatedResponse,
  publicUrl: string,
): string {
  const base = publicUrl.replace(/\/$/, '');
  const apiUploadUrl = session.api_upload_url || `${base}/api/v1/upload-sessions/files`;
  const completeUrl = session.complete_url || `${base}/api/v1/upload-sessions/complete`;
  const lines = [
    `Upload Session (short-lived, single-entry, append-only):`,
    `API Upload URL: ${apiUploadUrl}`,
    `Complete URL: ${completeUrl}`,
    `Upload Token: ${session.upload_token}`,
    `Expires At: ${session.expires_at}`,
    `Max Requests: ${session.max_requests}`,
  ];
  if (session.max_file_size_bytes !== undefined && session.max_file_size_bytes !== null) {
    lines.push(`Max File Size Bytes: ${session.max_file_size_bytes}`);
  }
  if (session.max_entry_size_bytes !== undefined && session.max_entry_size_bytes !== null) {
    lines.push(`Max Entry Size Bytes: ${session.max_entry_size_bytes}`);
  }
  if (session.current_entry_size_bytes !== undefined && session.current_entry_size_bytes !== null) {
    lines.push(`Current Entry Size Bytes: ${session.current_entry_size_bytes}`);
  }
  if (session.remaining_entry_size_bytes !== undefined && session.remaining_entry_size_bytes !== null) {
    lines.push(`Remaining Entry Size Bytes: ${session.remaining_entry_size_bytes}`);
  }
  lines.push(
    `Example (zero-dependency curl):`,
    `curl -fsSL -X POST "${apiUploadUrl}" -H "Authorization: Bearer ${session.upload_token}" -F "files=@/path/to/file.png" -F "finalize=true"`,
    `SECURITY: Never print or leak the plaintext Upload Token in user-facing chat messages or reports.`,
  );
  return lines.join('\n');
}

// contract: G13-W2
export const createUploadSessionTool = (client: RecteonClient, publicUrl: string): ToolDefinition => ({
  name: 'create_upload_session',
  description: `Issue a short-lived, single-entry, append-only upload session for an existing Recteon entry.

Use this when you need to append binary files (PNG, JPG, PDF, ZIP, etc.) from a networked sandbox to an existing entry without exposing long-lived API keys or cookies.

SECURITY & HONEST DELIVERY:
- Requires write scope on your connected credential and ownership of the target entry.
- Upload raw bytes directly using Authorization: Bearer <upload_token> with multipart/form-data and finalize=true on the final batch.
- NEVER print or disclose the plaintext upload_token in user-facing chat messages or reports.
- If your runtime has no file egress, report undelivered files honestly and provide ${publicUrl}/<slug>?action=upload instead of fabricating stand-ins.`,
  inputSchema: {
    type: 'object',
    properties: {
      slug: {
        type: 'string',
        description: 'Target existing entry slug (must be active and owned by you).',
      },
      ttl_seconds: {
        type: 'number',
        description: 'Optional session lifetime in seconds (60-1800, default 600).',
      },
      max_requests: {
        type: 'number',
        description: 'Optional maximum upload requests allowed for this session (1-30, default 10).',
      },
    },
    required: ['slug'],
  },
  handler: async (args: unknown, ctx: SessionContext): Promise<ToolResult> => {
    try {
      const params = schema.parse(args);
      const session = await client.createUploadSession(
        params.slug,
        {
          ...(params.ttl_seconds !== undefined ? { ttl_seconds: params.ttl_seconds } : {}),
          ...(params.max_requests !== undefined ? { max_requests: params.max_requests } : {}),
        },
        ctx.userToken,
        'create_upload_session',
      );
      const text = [
        `✓ Upload session created for entry "${session.entry_slug}"`,
        ``,
        `Entry URL: ${publicUrl.replace(/\/$/, '')}/${session.entry_slug}`,
        formatUploadSessionBlock(session, publicUrl),
      ].join('\n');
      return {
        content: [{ type: 'text', text }],
      };
    } catch (error) {
      return translateError(error, 'create upload session');
    }
  },
});
