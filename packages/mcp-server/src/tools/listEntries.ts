import { z } from 'zod';
import type { RecteonClient } from '../client.js';
import type { OriginSummary, SessionContext, ToolDefinition, ToolResult } from '../types.js';
import { formatOriginLabel, translateError } from './utils.js';

const schema = z.object({
  query: z.string().optional(),
  tags: z.array(z.string()).optional(),
  page: z.number().int().positive().optional(),
  per_page: z.number().int().positive().max(100).default(20),
  status: z.enum(['active', 'archived']).optional()
    .describe('Filter by entry status. Default: active only.'),
  created_by_agent: z.string().min(1).optional(),
  client_type: z.string().min(1).optional(),
  auth_type: z.string().min(1).optional(),
  created_by_auth_type: z.string().min(1).optional(),
  created_by_credential_id: z.number().int().positive().optional(),
  team: z.string().min(1).optional(),
  sort: z.enum(['relevance', 'newest', 'oldest']).optional()
    .describe('Sort order: relevance (default when query is set), newest (default otherwise), or oldest.'),
});

export const listEntriesTool = (client: RecteonClient): ToolDefinition => ({
  name: 'list_entries',
  description: 'List Recteon entries with optional search and filter.',
  inputSchema: {
    type: 'object',
    properties: {
      query: { type: 'string', description: 'Search query (full-text search)' },
      tags: { type: 'array', items: { type: 'string' } },
      page: { type: 'number', default: 1 },
      per_page: { type: 'number', default: 20 },
      status: {
        type: 'string',
        enum: ['active', 'archived'],
        description: 'Filter by entry status. Default: active only.',
      },
      created_by_agent: { type: 'string', description: 'Filter by creator agent_key' },
      client_type: { type: 'string', description: 'Filter by creator client_type' },
      auth_type: { type: 'string', description: 'Filter by creator auth_type (api_key, oauth, session)' },
      created_by_auth_type: { type: 'string', description: 'Alias for auth_type filter' },
      created_by_credential_id: { type: 'number', description: 'Filter by creator credential id' },
      team: { type: 'string', description: 'Filter entries shared with a specific team slug' },
      sort: {
        type: 'string',
        enum: ['relevance', 'newest', 'oldest'],
        description: 'Sort order: relevance (default when query is set), newest (default otherwise), or oldest',
      },
    },
  },
  handler: async (args: unknown, ctx: SessionContext): Promise<ToolResult> => {
    try {
      const params = schema.parse(args);
      const hasOriginFilters = Boolean(
        params.created_by_agent ||
        params.client_type ||
        params.auth_type ||
        params.created_by_auth_type ||
        params.created_by_credential_id !== undefined ||
        params.team ||
        params.sort,
      );
      const originFilters = hasOriginFilters
        ? {
            created_by_agent: params.created_by_agent,
            client_type: params.client_type,
            auth_type: params.auth_type,
            created_by_auth_type: params.created_by_auth_type,
            created_by_credential_id: params.created_by_credential_id,
            team: params.team,
            ...(params.sort ? { sort: params.sort } : {}),
          }
        : undefined;

      const result = originFilters
        ? await client.listEntries(
            ctx.userToken,
            params.page ?? 1,
            params.per_page ?? 20,
            params.query,
            params.tags,
            params.status,
            originFilters,
          )
        : await client.listEntries(
            ctx.userToken,
            params.page ?? 1,
            params.per_page ?? 20,
            params.query,
            params.tags,
            params.status,
          );

      if (result.items.length === 0) {
        return {
          content: [{ type: 'text', text: 'No entries found.' }],
        };
      }

      const entries = result.items
        .map((e, i) => {
          const fileCount = e.files?.length ?? 0;
          const originObj = e.origin && 'created_by' in e.origin
            ? e.origin.created_by
            : (e.origin as OriginSummary | null | undefined);
          const originLabel = formatOriginLabel(originObj);
          const teamsSuffix = e.teams?.length ? ` | Teams: ${e.teams.map((t) => t.slug).join(', ')}` : '';
          return `${i + 1}. ${e.summary} (${e.slug})\n   Files: ${fileCount} | Tags: ${e.tags?.join(', ') || 'none'} | ${e.is_public ? 'public' : 'private'}${teamsSuffix} | Origin: ${originLabel}`;
        })
        .join('\n\n');

      return {
        content: [{
          type: 'text',
          text: `Found ${result.total} entries (page ${result.page}/${Math.ceil(result.total / result.per_page)}):

${entries}`,
        }],
      };
    } catch (error) {
      return translateError(error, 'list entries');
    }
  },
});