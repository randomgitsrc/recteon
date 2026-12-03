import type { ToolDefinition } from '../types.js';

export function getProfileTool(): ToolDefinition {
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
      const profile: Record<string, string> = {
        id: `rc_user_${context.userId}`,
        ...(context.username ? { name: context.username, nickname: `${context.username} (Recteon)` } : {}),
      };
      return {
        isError: false,
        structuredContent: profile,
        content: [{ type: 'text', text: JSON.stringify(profile) }],
      };
    },
  };
}
