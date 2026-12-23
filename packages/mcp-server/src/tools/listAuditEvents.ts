import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type { SessionContext, ToolDefinition, ToolResult } from '../types.js';
import { formatOriginLabel, translateError } from './utils.js';

const schema = z.object({
  entry_slug: z.string().min(1).optional(),
  agent_key: z.string().min(1).optional(),
  action: z.string().min(1).optional(),
  limit: z.number().int().positive().max(200).optional(),
  offset: z.number().int().min(0).optional(),
});

export const listAuditEventsTool = (client: RecteonClient): ToolDefinition => ({
  name: 'list_audit_events',
  description: 'List entry audit events scoped to the authenticated user (read-only).',
  inputSchema: {
    type: 'object',
    properties: {
      entry_slug: { type: 'string', description: 'Filter by entry slug' },
      agent_key: { type: 'string', description: 'Filter by actor agent_key' },
      action: {
        type: 'string',
        description: 'Filter by action (create, update, delete, archive, restore, visibility_change, permission_denied)',
      },
      limit: { type: 'number', description: 'Maximum number of events to return (default: 50, max: 200)' },
      offset: { type: 'number', description: 'Number of events to skip (default: 0)' },
    },
    additionalProperties: false,
  },
  annotations: {
    readOnlyHint: true,
    destructiveHint: false,
    idempotentHint: true,
    openWorldHint: false,
  },
  securitySchemes: [{ type: 'oauth2', scopes: ['read'] }],
  _meta: {
    securitySchemes: [{ type: 'oauth2', scopes: ['read'] }],
  },
  handler: async (args: unknown, ctx: SessionContext): Promise<ToolResult> => {
    try {
      const params = schema.parse(args ?? {});
      const result = await client.listAuditEvents(ctx.userToken, params);

      if (result.items.length === 0) {
        return {
          content: [{ type: 'text', text: 'No audit events found.' }],
        };
      }

      const lines = result.items.map((ev, i) => {
        const actor = formatOriginLabel(ev.actor_snapshot ?? (
          ev.actor_auth_type ? { auth_type: ev.actor_auth_type } : null
        ));
        const toolSuffix = ev.mcp_tool_name ? ` | Tool: ${ev.mcp_tool_name}` : '';
        const refSuffix = ev.declared_session_ref ? ` | Ref: ${ev.declared_session_ref}` : '';
        const slug = ev.entry_slug ?? '(unknown)';
        const ts = ev.created_at ?? 'unknown time';
        return `${i + 1}. [${ts}] ${ev.action} on ${slug}\n   Actor: ${actor}${toolSuffix}${refSuffix}`;
      });

      return {
        content: [{
          type: 'text',
          text: `Found ${result.total} audit events (offset ${result.offset}, limit ${result.limit}):\n\n${lines.join('\n\n')}`,
        }],
      };
    } catch (error) {
      return translateError(error, 'list audit events');
    }
  },
});
