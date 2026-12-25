// @contract: G8-C2
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { promises as fs } from 'fs';
import * as os from 'os';
import * as path from 'path';
import { createEntryTool } from '../src/tools/createEntry.js';
import { publishFilesTool } from '../src/tools/publishFiles.js';
import { getEntryTool } from '../src/tools/getEntry.js';
import { listEntriesTool } from '../src/tools/listEntries.js';
import type { RecteonClient } from '../src/client.js';
import type { ServerConfig, SessionContext } from '../src/types.js';

const mockCtx: SessionContext = {
  userToken: 'rc_live_test_token',
  userId: 1,
  username: 'alice',
};

describe('G8 Multi-Team MCP Tool Contracts', () => {
  let mockClient: Record<string, ReturnType<typeof vi.fn>>;

  beforeEach(() => {
    mockClient = {
      createEntry: vi.fn(),
      getEntry: vi.fn(),
      listEntries: vi.fn(),
      fetchEntryRawAuthenticated: vi.fn(),
      fetchEntryRaw: vi.fn(),
      getBaseUrl: vi.fn().mockReturnValue('http://127.0.0.1:8000'),
    };
  });

  it('create_entry forwards team_ids and renders returned teams list', async () => {
    mockClient.createEntry.mockResolvedValue({
      id: 10,
      slug: 'multi-team-doc',
      summary: 'Cross-team RFC',
      files: [{ id: 1, filename: 'rfc.md', path: null, language: 'markdown', size: 12 }],
      created_at: '2026-12-24T00:00:00Z',
      expires_at: null,
      is_public: false,
      team_id: 'team-alpha',
      teams: [
        { slug: 'team-alpha', name: 'Alpha' },
        { slug: 'team-beta', name: 'Beta' },
      ],
    });

    const tool = createEntryTool(mockClient as unknown as RecteonClient, 'https://hub.recteon.com');
    const res = await tool.handler(
      {
        summary: 'Cross-team RFC',
        files: [{ filename: 'rfc.md', content: '# RFC' }],
        team_ids: ['team-alpha', 'team-beta'],
      },
      mockCtx,
    );

    expect(mockClient.createEntry).toHaveBeenCalledWith(
      expect.objectContaining({
        summary: 'Cross-team RFC',
        team_ids: ['team-alpha', 'team-beta'],
      }),
      mockCtx.userToken,
    );
    const text = res.content[0]?.text ?? '';
    expect(text).toContain('Teams: team-alpha, team-beta');
    expect(text).toContain('Visibility: private');
  });

  it('create_entry omits team_ids and is_public when caller relies on credential defaults', async () => {
    mockClient.createEntry.mockResolvedValue({
      id: 11,
      slug: 'cred-default-doc',
      summary: 'Default policy doc',
      files: [{ id: 1, filename: 'note.md', path: null, language: 'markdown', size: 5 }],
      created_at: '2026-12-24T00:00:00Z',
      expires_at: null,
      is_public: false,
      teams: [{ slug: 'default-team', name: 'Default Team' }],
    });

    const tool = createEntryTool(mockClient as unknown as RecteonClient, 'https://hub.recteon.com');
    await tool.handler(
      {
        summary: 'Default policy doc',
        files: [{ filename: 'note.md', content: 'hello' }],
      },
      mockCtx,
    );

    const payload = mockClient.createEntry.mock.calls[0][0] as Record<string, unknown>;
    expect(payload.team_ids).toBeUndefined();
    expect(payload.team_id).toBeUndefined();
    expect(payload.is_public).toBeUndefined();
  });

  it('publish_files forwards team_ids and prints Teams in output', async () => {
    const tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), 'recteon-g8-'));
    const sampleFile = path.join(tmpDir, 'spec.md');
    await fs.writeFile(sampleFile, '# Multi-team spec\n', 'utf-8');

    try {
      mockClient.createEntry.mockResolvedValue({
        id: 12,
        slug: 'pub-multi-team',
        files: [{ id: 1, filename: 'spec.md', path: 'spec.md', language: 'markdown', size: 18 }],
        created_at: '2026-12-24T00:00:00Z',
        expires_at: null,
        is_public: false,
        teams: [
          { slug: 'team-alpha', name: 'Alpha' },
          { slug: 'team-beta', name: 'Beta' },
        ],
      });

      const cfg = {
        publicUrl: 'https://hub.recteon.com',
        recteonUrl: 'http://127.0.0.1:8000',
        trustAllPaths: false,
        allowedPaths: [tmpDir],
      } as unknown as ServerConfig;

      const tool = publishFilesTool(mockClient as unknown as RecteonClient, cfg);
      const res = await tool.handler(
        {
          summary: 'Published multi-team files',
          paths: [sampleFile],
          team_ids: ['team-alpha', 'team-beta'],
        },
        mockCtx,
      );

      expect(mockClient.createEntry).toHaveBeenCalledWith(
        expect.objectContaining({
          team_ids: ['team-alpha', 'team-beta'],
        }),
        mockCtx.userToken,
      );
      expect(res.content[0]?.text ?? '').toContain('Teams: team-alpha, team-beta');
    } finally {
      await fs.rm(tmpDir, { recursive: true, force: true });
    }
  });

  it('get_entry exposes caller-scoped teams array and legacy team fallback', async () => {
    mockClient.fetchEntryRawAuthenticated.mockResolvedValue({
      slug: 'multi-team-doc',
      summary: 'Cross-team RFC',
      tags: ['rfc'],
      created_at: '2026-12-24T00:00:00Z',
      raw_url: 'https://hub.recteon.com/api/v1/entries/multi-team-doc/raw',
      team: { slug: 'team-alpha', name: 'Alpha' },
      teams: [
        { slug: 'team-alpha', name: 'Alpha' },
        { slug: 'team-beta', name: 'Beta' },
      ],
      files: [
        {
          id: 1,
          filename: 'rfc.md',
          path: null,
          language: 'markdown',
          is_binary: false,
          size: 5,
          content: '# RFC',
          content_encoding: 'utf-8',
          file_url: null,
        },
      ],
    });
    mockClient.getEntry.mockResolvedValue({
      id: 10,
      slug: 'multi-team-doc',
      summary: 'Cross-team RFC',
      tags: ['rfc'],
      files: [],
      created_at: '2026-12-24T00:00:00Z',
      expires_at: null,
      is_public: false,
      teams: [
        { slug: 'team-alpha', name: 'Alpha' },
        { slug: 'team-beta', name: 'Beta' },
      ],
    });

    const tool = getEntryTool(mockClient as unknown as RecteonClient, {
      recteonUrl: 'http://127.0.0.1:8000',
      publicUrl: 'https://hub.recteon.com',
    });
    const res = await tool.handler({ ref: 'multi-team-doc' }, mockCtx);
    const parsed = JSON.parse(res.content[0]?.text ?? '{}');
    expect(parsed.teams).toEqual([
      { slug: 'team-alpha', name: 'Alpha' },
      { slug: 'team-beta', name: 'Beta' },
    ]);
    expect(parsed.team).toEqual({ slug: 'team-alpha', name: 'Alpha' });
  });

  it('list_entries forwards team filter and displays Teams in summary lines', async () => {
    mockClient.listEntries.mockResolvedValue({
      items: [
        {
          id: 10,
          slug: 'multi-team-doc',
          summary: 'Cross-team RFC',
          tags: ['rfc'],
          files: [{ id: 1, filename: 'rfc.md', path: null, language: 'markdown', size: 5 }],
          created_at: '2026-12-24T00:00:00Z',
          expires_at: null,
          is_public: false,
          teams: [
            { slug: 'team-alpha', name: 'Alpha' },
            { slug: 'team-beta', name: 'Beta' },
          ],
        },
      ],
      total: 1,
      page: 1,
      per_page: 20,
    });

    const tool = listEntriesTool(mockClient as unknown as RecteonClient);
    const res = await tool.handler({ team: 'team-beta' }, mockCtx);

    expect(mockClient.listEntries).toHaveBeenCalledWith(
      mockCtx.userToken,
      1,
      20,
      undefined,
      undefined,
      undefined,
      expect.objectContaining({ team: 'team-beta' }),
    );
    expect(res.content[0]?.text ?? '').toContain('Teams: team-alpha, team-beta');
  });
});
