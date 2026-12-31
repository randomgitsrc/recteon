import { describe, it, expect, vi, afterEach } from 'vitest';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import type { RecteonClient } from '../src/client.js';
import type { ServerConfig } from '../src/config.js';
import { listEntriesTool } from '../src/tools/listEntries.js';
import { createEntryTool } from '../src/tools/createEntry.js';
import { publishFilesTool } from '../src/tools/publishFiles.js';
import { getProfileTool } from '../src/tools/getProfile.js';
import { registerEntryResources } from '../src/resources.js';
import type { SessionContext } from '../src/types.js';
import type { Server } from '@modelcontextprotocol/sdk/server/index.js';

const baseCtx: SessionContext = {
  userToken: 'rc_live_contract_test',
  userId: 7,
  username: 'alice',
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Backend-MCP contract alignment regressions (rmqyxb & sibling drift)', () => {
  it('list_entries reads EntryListItem.file_count (without files array) and falls back to team.slug', async () => {
    const listEntries = vi.fn().mockResolvedValue({
      total: 2,
      page: 1,
      per_page: 20,
      items: [
        {
          id: 101,
          slug: 'multi-file',
          summary: 'Multi-file entry',
          tags: ['docs'],
          status: 'active',
          file_count: 4,
          is_public: false,
          team_id: 9,
          team: { slug: 'javis-lab', name: 'Javis Lab' },
          teams: [],
          created_at: '2026-12-30T00:00:00Z',
          expires_at: null,
          origin: {
            auth_type: 'oauth',
            agent_key: 'gemini-h',
            display_label: 'Gemini',
            client_type: 'gemini',
          },
        },
        {
          id: 102,
          slug: 'zero-file',
          summary: 'Empty entry',
          tags: [],
          status: 'active',
          file_count: 0,
          is_public: true,
          team_id: null,
          team: null,
          teams: [],
          created_at: '2026-12-30T01:00:00Z',
          expires_at: null,
          origin: null,
        },
      ],
    });

    const tool = listEntriesTool({ listEntries } as unknown as RecteonClient);
    const res = await tool.handler({}, baseCtx);
    const text = res.content[0].text ?? '';

    expect(text).toContain('Multi-file entry (multi-file)');
    expect(text).toContain('Files: 4');
    expect(text).toContain('Teams: javis-lab');
    expect(text).toContain('Empty entry (zero-file)');
    expect(text).toContain('Files: 0');
  });

  it('create_entry never prints numeric team_id as team slug and renders team.slug + Created By', async () => {
    const createEntry = vi.fn().mockResolvedValue({
      id: 55,
      slug: 'team-num',
      url: 'https://hub.recteon.com/team-num',
      is_public: false,
      owner_id: 7,
      expires_at: null,
      created_at: '2026-12-31T00:00:00Z',
      files: [{ id: 1, filename: 'report.md', path: null, language: 'markdown', size: 120, sha256: 'abc' }],
      team_id: 42,
      team: { slug: 'eng-team', name: 'Eng Team' },
      teams: [],
      origin: {
        created_by: {
          auth_type: 'api_key',
          agent_key: 'codex-bot',
          display_label: 'Codex Bot',
        },
        updated_by: null,
        declared_context: null,
      },
    });

    const tool = createEntryTool({ createEntry } as unknown as RecteonClient, 'https://hub.recteon.com');
    const res = await tool.handler(
      {
        summary: 'Team Numeric Guard',
        files: [{ filename: 'report.md', content: '# Report' }],
      },
      baseCtx,
    );

    const text = res.content[0].text ?? '';
    expect(text).toContain('Team: eng-team');
    expect(text).not.toContain('Team: 42');
    expect(text).toContain('Created By: Codex Bot (codex-bot)');
  });

  it('publish_files falls back to entry.team.slug / params.team_id when teams array is empty', async () => {
    const tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), 'rc-contract-'));
    try {
      const filePath = path.join(tmpDir, 'notes.md');
      await fs.writeFile(filePath, '# Hello', 'utf-8');

      const createEntry = vi.fn().mockResolvedValue({
        id: 77,
        slug: 'pub-team',
        url: 'https://hub.recteon.com/pub-team',
        is_public: false,
        owner_id: 7,
        expires_at: null,
        created_at: '2026-12-31T00:00:00Z',
        files: [{ id: 1, filename: 'notes.md', path: null, language: 'markdown', size: 7, sha256: 'deadbeef' }],
        team_id: 11,
        team: { slug: 'ops-team', name: 'Ops Team' },
        teams: [],
      });

      const config = {
        mode: 'local',
        recteonUrl: 'https://hub.recteon.com',
        publicUrl: 'https://hub.recteon.com',
        allowedPaths: [tmpDir],
        trustAllPaths: false,
        corsOrigins: [],
        pathNamespaces: {},
        configSource: 'env',
        configPath: null,
      } as unknown as ServerConfig;

      const tool = publishFilesTool({ createEntry } as unknown as RecteonClient, config);
      const res = await tool.handler(
        {
          summary: 'Publish Team Fallback',
          paths: [filePath],
          team_id: 'ops-team',
        },
        baseCtx,
      );

      const text = res.content[0].text ?? '';
      expect(text).toContain('Teams: ops-team');
    } finally {
      await fs.rm(tmpDir, { recursive: true, force: true });
    }
  });

  it('get_profile exposes default_team_slug in outputSchema and structuredContent', async () => {
    const cred = {
      id: 15,
      auth_type: 'api_key',
      agent_key: 'qa-bot',
      display_label: 'QA Bot',
      client_type: 'claude',
      default_team_id: 9,
      default_team_slug: 'javis-lab',
      default_visibility: 'team',
      delete_policy: 'own_only',
      scopes: ['read', 'write'],
    };

    const tool = getProfileTool({
      getMe: vi.fn().mockResolvedValue({ id: 7, username: 'alice', credential: cred }),
    } as unknown as RecteonClient);

    const schemaProps = (tool.outputSchema as {
      properties?: { credential?: { properties?: Record<string, unknown> } };
    })?.properties?.credential?.properties;
    expect(schemaProps).toHaveProperty('default_team_slug');

    const res = await tool.handler({}, baseCtx);
    expect(res.structuredContent?.credential).toEqual(cred);
  });

  it('resources serializer preserves teams array and file sha256 on non-markdown entries', async () => {
    const handlers = new Map<unknown, (req: unknown) => Promise<unknown>>();
    const fakeServer = {
      setRequestHandler: vi.fn((schema: unknown, handler: (req: unknown) => Promise<unknown>) => {
        handlers.set(schema, handler);
      }),
    } as unknown as Server;

    const client = {
      fetchEntryRawAuthenticated: vi.fn().mockResolvedValue({
        slug: 'json-entry',
        summary: 'JSON payload',
        tags: ['data'],
        created_at: '2026-12-31T00:00:00Z',
        raw_url: 'https://hub.recteon.com/api/v1/entries/json-entry/raw',
        team: { slug: 'team-a', name: 'Team A' },
        teams: [
          { slug: 'team-a', name: 'Team A' },
          { slug: 'team-b', name: 'Team B' },
        ],
        files: [
          {
            id: 1,
            filename: 'data.json',
            path: null,
            language: 'json',
            is_binary: false,
            size: 16,
            sha256: '0123456789abcdef',
            content: '{"ok":true}',
            content_encoding: 'utf-8',
            file_url: null,
          },
        ],
      }),
    } as unknown as RecteonClient;

    registerEntryResources(fakeServer, client, () => baseCtx);
    const readHandler = Array.from(handlers.values())[1];
    const result = (await readHandler({ params: { uri: 'recteon://entry/json-entry' } })) as {
      contents: Array<{ mimeType: string; text: string }>;
    };

    expect(result.contents[0].mimeType).toBe('application/json');
    const parsed = JSON.parse(result.contents[0].text);
    expect(parsed.teams).toEqual([
      { slug: 'team-a', name: 'Team A' },
      { slug: 'team-b', name: 'Team B' },
    ]);
    expect(parsed.files[0].sha256).toBe('0123456789abcdef');
  });
});
