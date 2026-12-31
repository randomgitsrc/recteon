import type { RecteonClient } from '../client.js';
import type { CredentialInfo, ToolDefinition } from '../types.js';

export function getProfileTool(client?: RecteonClient): ToolDefinition {
  return {
    name: 'get_profile',
    description:
      'Return the Recteon user profile represented by this request\'s authenticated credentials. ' +
      'The opaque id is stable across token refresh, reconnection, and display-name changes.',
    inputSchema: {
      type: 'object',
      properties: {},
      additionalProperties: false,
    },
    outputSchema: {
      $schema: 'https://json-schema.org/draft/2020-12/schema',
      type: 'object',
      properties: {
        id: {
          type: 'string',
          minLength: 1,
          pattern: '\\S',
          description: 'Stable opaque Recteon user profile identifier.',
        },
        name: {
          type: 'string',
          description: 'Username for the authenticated profile.',
        },
        nickname: {
          type: 'string',
          description: 'Human-readable label for distinguishing connected Recteon accounts.',
        },
        credential: {
          type: 'object',
          description: 'Introspection metadata for the active API key or OAuth credential.',
          properties: {
            id: { type: ['number', 'null'] },
            auth_type: { type: ['string', 'null'] },
            agent_key: { type: ['string', 'null'] },
            display_label: { type: ['string', 'null'] },
            client_type: { type: ['string', 'null'] },
            default_team_id: { type: ['integer', 'string', 'null'] },
            default_team_slug: { type: ['string', 'null'] },
            default_visibility: { type: ['string', 'null'] },
            delete_policy: { type: ['string', 'null'] },
            scopes: { type: 'array', items: { type: 'string' } },
          },
          additionalProperties: true,
        },
      },
      required: ['id'],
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
      'openai/profile': true,
      securitySchemes: [{ type: 'oauth2', scopes: ['read'] }],
    },
    handler: async (_args, context) => {
      if (!Number.isFinite(context.userId) || context.userId <= 0) {
        return {
          isError: true,
          content: [{ type: 'text', text: 'Profile identity unavailable.' }],
        };
      }
      let credential: CredentialInfo | null | undefined = context.credential;
      if (credential === undefined && client && typeof client.getMe === 'function') {
        try {
          const me = await client.getMe(context.userToken);
          credential = me?.credential ?? null;
        } catch {
          // Stay backward-compatible when /api/v1/auth/me is unreachable or unmocked.
          credential = null;
        }
      }
      const profile: Record<string, unknown> = {
        id: `rc_user_${context.userId}`,
        ...(context.username ? { name: context.username, nickname: `${context.username} (Recteon)` } : {}),
        ...(credential ? { credential } : {}),
      };
      return {
        isError: false,
        structuredContent: profile,
        content: [{ type: 'text', text: JSON.stringify(profile) }],
      };
    },
  };
}
