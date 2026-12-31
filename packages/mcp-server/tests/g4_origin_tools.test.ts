import { describe, it, expect, vi, afterEach } from 'vitest';
import { mcpToolContext, RecteonClient } from '../src/client.js';
import { createTools } from '../src/tools/index.js';
import { getProfileTool } from '../src/tools/getProfile.js';
import { listEntriesTool } from '../src/tools/listEntries.js';
import { getEntryTool } from '../src/tools/getEntry.js';
import { createEntryTool } from '../src/tools/createEntry.js';
import { listAuditEventsTool } from '../src/tools/listAuditEvents.js';
import type { SessionContext } from '../src/types.js';

const baseCtx: SessionContext = {
  userToken: 'rc_live_test_token',
  userId: 7,
  username: 'alice',
};

const baseConfig = {
  recteonUrl: 'https://recteon.example.com',
  publicUrl: 'https://recteon.example.com',
  mode: 'remote' as const,
  allowedPaths: [],
  corsOrigins: [],
  pathNamespaces: {},
  configSource: 'env' as const,
  configPath: null,
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe('G4-C5: MCP origin provenance, credential introspection, and audit tools', () => {
  it('registers list_audit_events with read scope in remote and local modes', () => {
    const client = new RecteonClient({ recteonUrl: 'https://recteon.example.com' });

    const remoteTools = createTools(client, { ...baseConfig, mode: 'remote' });
    const localTools = createTools(client, { ...baseConfig, mode: 'local' });

    for (const toolList of [remoteTools, localTools]) {
      const auditTool = toolList.find((t) => t.name === 'list_audit_events');
      expect(auditTool).toBeDefined();
      expect(auditTool?.annotations?.readOnlyHint).toBe(true);
      expect(auditTool?.securitySchemes).toEqual([{ type: 'oauth2', scopes: ['read'] }]);
    }
  });

  it('get_profile includes credential introspection when present and stays backward compatible when absent', async () => {
    const cred = {
      id: 12,
      auth_type: 'oauth',
      agent_key: 'gemini-main',
      display_label: 'Gemini Connected App',
      client_type: 'gemini',
      default_team_id: 'core',
      default_visibility: 'team',
      delete_policy: 'own_only',
      scopes: ['read', 'write'],
    };

    const clientWithCred = {
      getMe: vi.fn().mockResolvedValue({ id: 7, username: 'alice', credential: cred }),
    } as unknown as RecteonClient;

    const toolWithClient = getProfileTool(clientWithCred);
    const res = await toolWithClient.handler({}, baseCtx);
    expect(res.isError).toBe(false);
    expect(res.structuredContent).toEqual({
      id: 'rc_user_7',
      name: 'alice',
      nickname: 'alice (Recteon)',
      credential: cred,
    });
    expect(clientWithCred.getMe).toHaveBeenCalledWith('rc_live_test_token');

    // Uses context.credential directly when already attached by server auth
    const resCtx = await toolWithClient.handler({}, { ...baseCtx, credential: cred });
    expect(resCtx.structuredContent?.credential).toEqual(cred);

    // Backward compatible when backend omits credential
    const clientLegacy = {
      getMe: vi.fn().mockResolvedValue({ id: 7, username: 'alice' }),
    } as unknown as RecteonClient;
    const resLegacy = await getProfileTool(clientLegacy).handler({}, baseCtx);
    expect(resLegacy.structuredContent).toEqual({
      id: 'rc_user_7',
      name: 'alice',
      nickname: 'alice (Recteon)',
    });
    expect('credential' in (resLegacy.structuredContent ?? {})).toBe(false);
  });

  it('list_entries forwards origin filters and formats origin summaries (with Legacy / Unknown fallback)', async () => {
    const listEntries = vi.fn().mockResolvedValue({
      total: 2,
      page: 1,
      per_page: 20,
      items: [
        {
          id: 1,
          slug: 'abc123',
          summary: 'From Agent',
          tags: ['g4'],
          file_count: 3,
          created_at: '2026-12-23T00:00:00Z',
          expires_at: null,
          is_public: false,
          origin: {
            auth_type: 'api_key',
            credential_id: 5,
            agent_key: 'opencode-bot',
            display_label: 'OpenCode Bot',
            client_type: 'opencode',
          },
        },
        {
          id: 2,
          slug: 'legacy1',
          summary: 'Old Entry',
          tags: [],
          file_count: 0,
          created_at: '2025-01-01T00:00:00Z',
          expires_at: null,
          is_public: true,
          origin: null,
        },
      ],
    });
    const client = { listEntries } as unknown as RecteonClient;

    const tool = listEntriesTool(client);
    const res = await tool.handler({
      created_by_agent: 'opencode-bot',
      client_type: 'opencode',
      auth_type: 'api_key',
    }, baseCtx);

    expect(listEntries).toHaveBeenCalledWith(
      'rc_live_test_token',
      1,
      20,
      undefined,
      undefined,
      undefined,
      {
        created_by_agent: 'opencode-bot',
        client_type: 'opencode',
        auth_type: 'api_key',
        created_by_auth_type: undefined,
        created_by_credential_id: undefined,
      },
    );
    const text = res.content[0].text ?? '';
    expect(text).toContain('Files: 3');
    expect(text).toContain('Files: 0');
    expect(text).toContain('Origin: OpenCode Bot (opencode-bot)');
    expect(text).toContain('Origin: Legacy / Unknown');
  });

  it('get_entry supports include_audit, renders origin and audit_events, and handles legacy null origin', async () => {
    const client = {
      getBaseUrl: () => 'https://recteon.example.com',
      fetchEntryRawAuthenticated: vi.fn().mockResolvedValue({
        slug: 'abc123',
        summary: 'Spec',
        tags: [],
        created_at: '2026-12-23T00:00:00Z',
        raw_url: 'https://recteon.example.com/api/v1/entries/abc123/raw',
        team: { slug: 'core', name: 'Core' },
        files: [{
          id: 1,
          filename: 'spec.md',
          path: null,
          language: 'markdown',
          is_binary: false,
          size: 5,
          content: 'hello',
          content_encoding: null,
          file_url: null,
        }],
      }),
      getEntry: vi.fn().mockResolvedValue({
        id: 1,
        slug: 'abc123',
        summary: 'Spec',
        tags: [],
        files: [],
        created_at: '2026-12-23T00:00:00Z',
        expires_at: null,
        is_public: false,
        origin: {
          created_by: {
            auth_type: 'oauth',
            agent_key: 'gemini-app',
            display_label: 'Gemini App',
            client_type: 'gemini',
          },
          updated_by: null,
          declared_context: { client_ref: 'run-42', verified: false },
        },
        audit_events: [
          {
            id: 99,
            entry_slug: 'abc123',
            action: 'create',
            mcp_tool_name: 'create_entry',
            created_at: '2026-12-23T00:00:00Z',
          },
        ],
      }),
    } as unknown as RecteonClient;

    const tool = getEntryTool(client);
    const res = await tool.handler({ ref: 'abc123', include_audit: true }, baseCtx);
    expect(client.getEntry).toHaveBeenCalledWith('abc123', 'rc_live_test_token', { includeAudit: true });

    const parsed = JSON.parse(res.content[0].text ?? '{}');
    expect(parsed.origin.created_by).toBe('Gemini App (gemini-app)');
    expect(parsed.origin.updated_by).toBe('Legacy / Unknown');
    expect(parsed.origin.declared_context).toEqual({ client_ref: 'run-42', verified: false });
    expect(parsed.audit_events).toHaveLength(1);
    expect(parsed.audit_events[0].action).toBe('create');
  });

  it('create_entry forwards client_ref and echoes Created By, Visibility, Team, and Title', async () => {
    const createEntry = vi.fn().mockResolvedValue({
      id: 10,
      slug: 'new123',
      summary: 'My Summary',
      files: [{ id: 1, filename: 'note.md', path: null, language: 'md', size: 12 }],
      created_at: '2026-12-23T00:00:00Z',
      expires_at: null,
      is_public: false,
      team_id: 3,
      team: { slug: 'core', name: 'Core' },
      origin: {
        created_by: {
          auth_type: 'api_key',
          agent_key: 'ci-agent',
          display_label: 'CI Agent',
        },
      },
    });
    const client = { createEntry } as unknown as RecteonClient;
    const tool = createEntryTool(client, 'https://recteon.example.com');

    const res = await tool.handler({
      summary: 'My Summary',
      files: [{ filename: 'note.md', content: '# Hi' }],
      client_ref: 'job-2026-12',
    }, baseCtx);

    expect(createEntry).toHaveBeenCalledWith(
      expect.objectContaining({
        summary: 'My Summary',
        client_ref: 'job-2026-12',
      }),
      'rc_live_test_token',
    );
    const text = res.content[0].text ?? '';
    expect(text).toContain('Title: My Summary');
    expect(text).not.toContain('Title: undefined');
    expect(text).toContain('Visibility: private');
    expect(text).toContain('Team: core');
    expect(text).toContain('Created By: CI Agent (ci-agent)');
  });

  it('list_audit_events formats audit events and empty state cleanly', async () => {
    const listAuditEvents = vi.fn().mockResolvedValueOnce({
      total: 1,
      limit: 10,
      offset: 0,
      items: [
        {
          id: 1,
          entry_slug: 'abc123',
          action: 'permission_denied',
          actor_snapshot: {
            display_label: 'Readonly Bot',
            agent_key: 'ro-bot',
          },
          mcp_tool_name: 'delete_entry',
          declared_session_ref: 'sess-7',
          created_at: '2026-12-23T00:01:00Z',
        },
      ],
    }).mockResolvedValueOnce({
      total: 0,
      limit: 50,
      offset: 0,
      items: [],
    });

    const client = { listAuditEvents } as unknown as RecteonClient;
    const tool = listAuditEventsTool(client);

    const res = await tool.handler({
      entry_slug: 'abc123',
      agent_key: 'ro-bot',
      action: 'permission_denied',
      limit: 10,
      offset: 0,
    }, baseCtx);
    expect(listAuditEvents).toHaveBeenCalledWith('rc_live_test_token', {
      entry_slug: 'abc123',
      agent_key: 'ro-bot',
      action: 'permission_denied',
      limit: 10,
      offset: 0,
    });
    const text = res.content[0].text ?? '';
    expect(text).toContain('permission_denied on abc123');
    expect(text).toContain('Actor: Readonly Bot (ro-bot)');
    expect(text).toContain('Tool: delete_entry');
    expect(text).toContain('Ref: sess-7');

    const emptyRes = await tool.handler({}, baseCtx);
    expect(emptyRes.content[0].text).toBe('No audit events found.');
  });

  it('RecteonClient forwards X-Recteon-MCP-Tool from mcpToolContext and explicit arg', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async () =>
      new Response(JSON.stringify({ items: [], total: 0, limit: 50, offset: 0 }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      }),
    );

    const client = new RecteonClient({ recteonUrl: 'https://recteon.example.com' });

    await mcpToolContext.run('list_audit_events', async () => {
      await client.listAuditEvents('rc_live_abc', { entry_slug: 'slug1', action: 'create' });
    });
    const [url1, init1] = fetchMock.mock.calls[0];
    expect(String(url1)).toContain('/api/v1/entries/audit-events?');
    expect(String(url1)).toContain('entry_slug=slug1');
    expect(String(url1)).toContain('action=create');
    expect((init1?.headers as Record<string, string>)['X-Recteon-MCP-Tool']).toBe('list_audit_events');

    await client.listAuditEvents('rc_live_abc', undefined, 'custom_tool');
    const [, init2] = fetchMock.mock.calls[1];
    expect((init2?.headers as Record<string, string>)['X-Recteon-MCP-Tool']).toBe('custom_tool');

    await client.listAuditEvents('rc_live_abc');
    const [, init3] = fetchMock.mock.calls[2];
    expect((init3?.headers as Record<string, string>)['X-Recteon-MCP-Tool']).toBeUndefined();
  });
});
