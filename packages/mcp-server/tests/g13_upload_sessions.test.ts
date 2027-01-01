/**
 * Contract tests for G13-W2:
 * - create_entry supports request_upload_session & files: [] for binary-only entries
 * - create_upload_session minimal MCP tool
 * - 0-file entry compatibility in assertRawResponse
 * - update_entry remains absent
 *
 * # contract: G13-W2
 */

import { describe, it, expect, vi, afterEach } from 'vitest';
import { RecteonClient } from '../src/client.js';
import { createEntryTool } from '../src/tools/createEntry.js';
import { createUploadSessionTool } from '../src/tools/createUploadSession.js';
import { createTools } from '../src/tools/index.js';
import type { SessionContext, UploadSessionCreatedResponse } from '../src/types.js';

const BASE_URL = 'https://hub.recteon.com';

const MOCK_CTX: SessionContext = {
  userToken: 'test-user-token',
};

const MOCK_SESSION: UploadSessionCreatedResponse = {
  id: 42,
  entry_slug: 'bin123',
  token_prefix: 'rctn_up_abcd1234',
  upload_token: 'rctn_up_abcd1234_secret_token_value',
  api_upload_url: `${BASE_URL}/api/v1/upload-sessions/files`,
  complete_url: `${BASE_URL}/api/v1/upload-sessions/complete`,
  status: 'active',
  max_requests: 10,
  request_count: 0,
  created_at: '2026-12-29T00:00:00Z',
  expires_at: '2026-12-29T00:10:00Z',
};

describe('G13-W2: MCP create_entry & create_upload_session', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('registers create_upload_session and G16 update_entry in remote mode without local_path', () => {
    const client = new RecteonClient({ baseUrl: BASE_URL });
    const tools = createTools(client, BASE_URL, { mode: 'remote' });
    const names = tools.map((t) => t.name);
    expect(names).toContain('create_upload_session');
    expect(names).toContain('update_entry');
    const updateTool = tools.find((t) => t.name === 'update_entry')!;
    const upsertsSchema = ((updateTool.inputSchema as { properties?: Record<string, any> }).properties?.upserts?.items?.properties) ?? {};
    expect(upsertsSchema).not.toHaveProperty('local_path');
  });

  it('create_entry rejects empty files when request_upload_session is false/omitted', async () => {
    const client = new RecteonClient({ baseUrl: BASE_URL });
    const createSpy = vi.spyOn(client, 'createEntry');
    const tool = createEntryTool(client, BASE_URL);

    const res = await tool.handler({ summary: 'Empty without session', files: [] }, MOCK_CTX);
    expect(res.isError).toBe(true);
    expect(createSpy).not.toHaveBeenCalled();
  });

  it('create_entry with request_upload_session=true allows files: [] and returns curl + security guard', async () => {
    const client = new RecteonClient({ baseUrl: BASE_URL });
    const createSpy = vi.spyOn(client, 'createEntry').mockResolvedValue({
      id: 99,
      slug: 'bin123',
      summary: 'Binary-only assets',
      files: [],
      tags: [],
      is_public: true,
      created_at: '2026-12-29T00:00:00Z',
      updated_at: '2026-12-29T00:00:00Z',
      upload_session: MOCK_SESSION,
    });
    const sessionSpy = vi.spyOn(client, 'createUploadSession');
    const tool = createEntryTool(client, BASE_URL);

    const res = await tool.handler(
      { summary: 'Binary-only assets', files: [], request_upload_session: true },
      MOCK_CTX,
    );
    expect(res.isError).toBeFalsy();
    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({ files: [], request_upload_session: true }),
      'test-user-token',
    );
    expect(sessionSpy).not.toHaveBeenCalled();

    const text = res.content[0].text;
    expect(text).toContain(`API Upload URL: ${BASE_URL}/api/v1/upload-sessions/files`);
    expect(text).toContain(`Complete URL: ${BASE_URL}/api/v1/upload-sessions/complete`);
    expect(text).toContain(`Upload Token: ${MOCK_SESSION.upload_token}`);
    expect(text).toContain('Authorization: Bearer');
    expect(text).toContain('-F "finalize=true"');
    expect(text).toMatch(/Never print or leak/i);
  });

  it('create_entry reports non-silent error with fallback URL when upload session issuance fails', async () => {
    const client = new RecteonClient({ baseUrl: BASE_URL });
    vi.spyOn(client, 'createEntry').mockResolvedValue({
      id: 100,
      slug: 'bin456',
      summary: 'Fallback test',
      files: [],
      tags: [],
      is_public: true,
      created_at: '2026-12-29T00:00:00Z',
      updated_at: '2026-12-29T00:00:00Z',
    });
    vi.spyOn(client, 'createUploadSession').mockRejectedValue(new Error('HTTP 403 Forbidden'));
    const tool = createEntryTool(client, BASE_URL);

    const res = await tool.handler(
      { summary: 'Fallback test', files: [], request_upload_session: true },
      MOCK_CTX,
    );
    expect(res.isError).toBeFalsy();
    const text = res.content[0].text;
    expect(text).toContain('Upload session could not be issued automatically: HTTP 403 Forbidden');
    expect(text).toContain('create_upload_session(slug="bin456")');
    expect(text).toContain(`${BASE_URL}/bin456?action=upload`);
  });

  it('create_entry surfaces backend upload_session_error without redundant fallback call', async () => {
    const client = new RecteonClient({ baseUrl: BASE_URL });
    vi.spyOn(client, 'createEntry').mockResolvedValue({
      id: 101,
      slug: 'bin789',
      summary: 'Backend partial failure recovery',
      files: [],
      tags: [],
      is_public: true,
      created_at: '2026-12-29T00:00:00Z',
      updated_at: '2026-12-29T00:00:00Z',
      upload_session: null,
      upload_session_error: 'Maximum active upload sessions per entry reached (3)',
    });
    const sessionSpy = vi.spyOn(client, 'createUploadSession');
    const tool = createEntryTool(client, BASE_URL);

    const res = await tool.handler(
      { summary: 'Backend partial failure recovery', files: [], request_upload_session: true },
      MOCK_CTX,
    );
    expect(res.isError).toBeFalsy();
    expect(sessionSpy).not.toHaveBeenCalled();

    const text = res.content[0].text;
    expect(text).toContain(`URL: ${BASE_URL}/bin789`);
    expect(text).toContain('Slug: bin789');
    expect(text).toContain('Upload session could not be issued automatically: Maximum active upload sessions per entry reached (3)');
    expect(text).toContain('create_upload_session(slug="bin789")');
  });

  it('create_upload_session issues session and propagates 403 read-only errors', async () => {
    const client = new RecteonClient({ baseUrl: BASE_URL });
    vi.spyOn(client, 'createUploadSession').mockResolvedValueOnce(MOCK_SESSION);
    const tool = createUploadSessionTool(client, BASE_URL);

    const okRes = await tool.handler({ slug: 'bin123', ttl_seconds: 300, max_requests: 3 }, MOCK_CTX);
    expect(okRes.isError).toBeFalsy();
    expect(okRes.content[0].text).toContain(`API Upload URL: ${BASE_URL}/api/v1/upload-sessions/files`);
    expect(okRes.content[0].text).toContain(MOCK_SESSION.upload_token);

    vi.spyOn(client, 'createUploadSession').mockRejectedValueOnce(new Error('403 Forbidden: write scope required'));
    const errRes = await tool.handler({ slug: 'bin123' }, MOCK_CTX);
    expect(errRes.isError).toBe(true);
    expect(errRes.content[0].text).toMatch(/403|Forbidden|write|permission/i);
  });

  it('RecteonClient.getEntryRaw accepts 0-file entries without throwing', async () => {
    const client = new RecteonClient({ baseUrl: BASE_URL });
    const mockFetch = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          slug: 'empty0',
          summary: 'Zero files yet',
          tags: [],
          is_public: true,
          files: [],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    vi.stubGlobal('fetch', mockFetch);

    const raw = await client.fetchEntryRaw(`${BASE_URL}/api/v1/entries/empty0/raw`);
    expect(raw.slug).toBe('empty0');
    expect(raw.files).toEqual([]);
  });
});
