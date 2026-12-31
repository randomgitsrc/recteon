/**
 * G15 Contract Tests (T104):
 * - G15-C1: OAuth singleflight deduplication (introspectToken & exchangeInboundSubjectToken) + error eviction
 * - G15-C2: get_entry mode (auto/manifest/preview), stats, ?file= + ?metadata_only=true, start_line/end_line slicing
 * - G15-C3: create_download_session tool (local & remote) + private binary download_note
 * - G15-C4: create_entry & append_files copy_files_from
 * - G15-C5: remote/local inline UTF-8 append, upload session limit discovery, authoritative sha256 receipts
 */

import { describe, it, expect, vi, afterEach } from 'vitest';
import { RecteonClient } from '../src/client.js';
import { createTools } from '../src/tools/index.js';
import { getEntryTool } from '../src/tools/getEntry.js';
import { createEntryTool } from '../src/tools/createEntry.js';
import { appendFilesTool } from '../src/tools/appendFiles.js';
import { createUploadSessionTool } from '../src/tools/createUploadSession.js';
import { createDownloadSessionTool } from '../src/tools/createDownloadSession.js';
import type { ServerConfig } from '../src/config.js';
import type { SessionContext, EntryRawResponse, DownloadSessionCreatedResponse } from '../src/types.js';

const BASE_URL = 'https://hub.recteon.com';

const CTX: SessionContext = {
  userToken: 'rc_live_test_token',
  userId: 1,
  username: 'alice',
};

function makeConfig(mode: 'local' | 'remote'): ServerConfig {
  return {
    recteonUrl: BASE_URL,
    publicUrl: BASE_URL,
    port: 33333,
    host: '127.0.0.1',
    corsOrigins: ['*'],
    logLevel: 'info',
    mode,
    allowedPaths: mode === 'local' ? ['/tmp'] : [],
    trustAllPaths: false,
    pathNamespaces: {},
    configSource: 'env',
    configPath: null,
  };
}

describe('G15-C1: OAuth singleflight deduplication', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('deduplicates concurrent exchangeInboundSubjectToken calls for the same subject token', async () => {
    let exchangeCalls = 0;
    const mockFetch = vi.fn(async (input: string | URL | Request) => {
      const url = String(input);
      if (url.endsWith('/api/v1/auth/oauth/exchange')) {
        exchangeCalls += 1;
        await new Promise((r) => setTimeout(r, 25));
        return new Response(
          JSON.stringify({
            access_token: 'at_downstream_1',
            expires_in: 300,
            user_id: 7,
            username: 'alice',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response('not found', { status: 404 });
    });
    vi.stubGlobal('fetch', mockFetch);

    const client = new RecteonClient({
      recteonUrl: BASE_URL,
      oauthEnabled: false,
      apiKey: 'rc_live_mcp_caller',
    });

    const results = await Promise.all([
      client.authenticateOAuthToken('at_inbound_same'),
      client.authenticateOAuthToken('at_inbound_same'),
      client.authenticateOAuthToken('at_inbound_same'),
    ]);

    expect(exchangeCalls).toBe(1);
    for (const res of results) {
      expect(res).toEqual({
        id: 7,
        username: 'alice',
        downstreamToken: 'at_downstream_1',
      });
    }
  });

  it('evicts failed singleflight exchange promise so subsequent calls retry cleanly', async () => {
    let exchangeCalls = 0;
    const mockFetch = vi.fn(async (input: string | URL | Request) => {
      const url = String(input);
      if (url.endsWith('/api/v1/auth/oauth/exchange')) {
        exchangeCalls += 1;
        await new Promise((r) => setTimeout(r, 15));
        if (exchangeCalls === 1) {
          return new Response('upstream error', { status: 500 });
        }
        return new Response(
          JSON.stringify({
            access_token: 'at_downstream_retry',
            expires_in: 300,
            user_id: 7,
            username: 'alice',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response('not found', { status: 404 });
    });
    vi.stubGlobal('fetch', mockFetch);

    const client = new RecteonClient({
      recteonUrl: BASE_URL,
      oauthEnabled: false,
      apiKey: 'rc_live_mcp_caller',
    });

    const first = await Promise.all([
      client.authenticateOAuthToken('at_flaky_token'),
      client.authenticateOAuthToken('at_flaky_token'),
    ]);
    expect(exchangeCalls).toBe(1);
    expect(first).toEqual([null, null]);

    const second = await client.authenticateOAuthToken('at_flaky_token');
    expect(exchangeCalls).toBe(2);
    expect(second).toEqual({
      id: 7,
      username: 'alice',
      downstreamToken: 'at_downstream_retry',
    });
  });

  it('deduplicates concurrent introspectToken calls when re-verifying cached grant', async () => {
    let exchangeCalls = 0;
    let introspectCalls = 0;
    const mockFetch = vi.fn(async (input: string | URL | Request) => {
      const url = String(input);
      if (url.endsWith('/api/v1/auth/oauth/exchange')) {
        exchangeCalls += 1;
        return new Response(
          JSON.stringify({
            access_token: 'at_downstream_cached',
            expires_in: 300,
            user_id: 7,
            username: 'alice',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.endsWith('/api/v1/auth/oauth/introspect')) {
        introspectCalls += 1;
        await new Promise((r) => setTimeout(r, 25));
        return new Response(
          JSON.stringify({ active: true, user_id: 7, username: 'alice', scopes: ['read', 'write'] }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response('not found', { status: 404 });
    });
    vi.stubGlobal('fetch', mockFetch);

    const client = new RecteonClient({
      recteonUrl: BASE_URL,
      oauthEnabled: false,
      apiKey: 'rc_live_mcp_caller',
    });

    await client.authenticateOAuthToken('at_cached_token');
    expect(exchangeCalls).toBe(1);

    const results = await Promise.all([
      client.authenticateOAuthToken('at_cached_token'),
      client.authenticateOAuthToken('at_cached_token'),
      client.authenticateOAuthToken('at_cached_token'),
    ]);
    expect(exchangeCalls).toBe(1);
    expect(introspectCalls).toBe(1);
    expect(results.every((r) => r?.downstreamToken === 'at_downstream_cached')).toBe(true);
  });
});

describe('G15-C2: get_entry progressive consumption & line slicing', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('auto mode returns manifest with zero content for large entries and skips redundant getEntry call', async () => {
    const client = new RecteonClient({ recteonUrl: BASE_URL });
    const manyFiles = Array.from({ length: 6 }, (_, i) => ({
      id: i + 1,
      filename: `file${i + 1}.md`,
      path: null,
      language: 'markdown',
      is_binary: false,
      size: 100,
      content: null,
      content_encoding: null,
      file_url: `${BASE_URL}/api/v1/entries/big/files/${i + 1}/content`,
      sha256: `sha-${i + 1}`,
    }));
    const rawSpy = vi.spyOn(client, 'fetchEntryRawAuthenticated').mockResolvedValue({
      slug: 'big',
      summary: 'Large entry',
      tags: [],
      created_at: '2026-12-30T00:00:00Z',
      is_public: false,
      file_count: 6,
      total_size_bytes: 600,
      files: manyFiles,
      raw_url: `${BASE_URL}/api/v1/entries/big/raw`,
    });
    const detailSpy = vi.spyOn(client, 'getEntry');

    const tool = getEntryTool(client, { recteonUrl: BASE_URL, publicUrl: BASE_URL });
    const res = await tool.handler({ ref: 'big' }, CTX);
    expect(res.isError).toBeFalsy();
    expect(rawSpy).toHaveBeenCalledTimes(1);
    expect(rawSpy).toHaveBeenCalledWith('big', CTX.userToken, { metadataOnly: true });
    expect(detailSpy).not.toHaveBeenCalled();

    const parsed = JSON.parse(res.content[0].text!);
    expect(parsed.mode).toBe('manifest');
    expect(parsed.file_count).toBe(6);
    expect(parsed.text_file_count).toBe(6);
    expect(parsed.binary_file_count).toBe(0);
    expect(parsed.total_size_bytes).toBe(600);
    expect(parsed.files.every((f: { content: unknown }) => f.content === null)).toBe(true);
  });

  it('single-file mode passes ?file= and slices lines with metadata', async () => {
    const client = new RecteonClient({ recteonUrl: BASE_URL });
    const rawSpy = vi.spyOn(client, 'fetchEntryRawAuthenticated').mockResolvedValue({
      slug: 'code',
      summary: 'Code entry',
      tags: [],
      created_at: '2026-12-30T00:00:00Z',
      is_public: true,
      file_count: 2,
      total_size_bytes: 200,
      files: [
        {
          id: 1,
          filename: 'app.ts',
          path: 'src/app.ts',
          language: 'typescript',
          is_binary: false,
          size: 100,
          content: 'line1\nline2\nline3\nline4\nline5',
          content_encoding: 'utf-8',
          file_url: null,
          sha256: 'abc123',
        },
      ],
      raw_url: `${BASE_URL}/api/v1/entries/code/raw`,
    });

    const tool = getEntryTool(client, { recteonUrl: BASE_URL, publicUrl: BASE_URL });
    const res = await tool.handler({ ref: 'code', file: 'src/app.ts', start_line: 2, end_line: 4 }, CTX);
    expect(res.isError).toBeFalsy();
    expect(rawSpy).toHaveBeenCalledWith('code', CTX.userToken, { file: 'src/app.ts' });

    const parsed = JSON.parse(res.content[0].text!);
    expect(parsed.mode).toBe('file');
    expect(parsed.files[0].content).toBe('line2\nline3\nline4');
    expect(parsed.files[0].total_lines).toBe(5);
    expect(parsed.files[0].returned_range).toBe('2-4');
    expect(parsed.files[0].truncated).toBe(true);
    expect(parsed.files[0].next_start_line).toBe(5);
  });

  it('private binary file download_note directs agents to create_download_session', async () => {
    const client = new RecteonClient({ recteonUrl: BASE_URL });
    vi.spyOn(client, 'fetchEntryRawAuthenticated').mockResolvedValue({
      slug: 'privbin',
      summary: 'Private binary',
      tags: [],
      created_at: '2026-12-30T00:00:00Z',
      is_public: false,
      file_count: 1,
      total_size_bytes: 1024,
      files: [
        {
          id: 9,
          filename: 'report.pdf',
          path: null,
          language: null,
          is_binary: true,
          size: 1024,
          content: null,
          content_encoding: null,
          file_url: `${BASE_URL}/api/v1/entries/privbin/files/9/content`,
          sha256: 'pdfsha',
        },
      ],
      raw_url: `${BASE_URL}/api/v1/entries/privbin/raw`,
    });

    const tool = getEntryTool(client, { recteonUrl: BASE_URL, publicUrl: BASE_URL });
    const res = await tool.handler({ ref: 'privbin', mode: 'preview' }, CTX);
    const parsed = JSON.parse(res.content[0].text!);
    expect(parsed.files[0].download_note).toContain('create_download_session');
    expect(parsed.files[0].download_note).toContain('privbin');
  });
});

describe('G15-C3: create_download_session', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('is registered in both local and remote modes', () => {
    const client = new RecteonClient({ recteonUrl: BASE_URL });
    expect(createTools(client, makeConfig('local')).map((t) => t.name)).toContain('create_download_session');
    expect(createTools(client, makeConfig('remote')).map((t) => t.name)).toContain('create_download_session');
  });

  it('returns dl_ token, per-file URLs + curl commands, and archive ZIP URL', async () => {
    const client = new RecteonClient({ recteonUrl: BASE_URL });
    const session: DownloadSessionCreatedResponse = {
      session_id: 12,
      entry_slug: 'privbin',
      token_prefix: 'dl_prefix',
      download_token: 'dl_secret_token_value',
      file_download_url_template: `${BASE_URL}/api/v1/download-sessions/files/{file_id}/content`,
      archive_download_url: `${BASE_URL}/api/v1/download-sessions/archive.zip`,
      status: 'active',
      max_requests: 20,
      request_count: 0,
      created_at: '2026-12-30T00:00:00Z',
      expires_at: '2026-12-30T00:15:00Z',
    };
    const manifest: EntryRawResponse = {
      slug: 'privbin',
      summary: 'Private binary',
      tags: [],
      created_at: '2026-12-30T00:00:00Z',
      files: [
        {
          id: 9,
          filename: 'report.pdf',
          path: 'docs/report.pdf',
          language: null,
          is_binary: true,
          size: 2048,
          content: null,
          content_encoding: null,
          file_url: null,
          sha256: 'pdfsha256',
        },
      ],
      raw_url: `${BASE_URL}/api/v1/entries/privbin/raw`,
    };

    const createSpy = vi.spyOn(client, 'createDownloadSession').mockResolvedValue(session);
    vi.spyOn(client, 'fetchEntryRawAuthenticated').mockResolvedValue(manifest);

    const tool = createDownloadSessionTool(client, BASE_URL);
    const res = await tool.handler({ slug: 'privbin', files: ['report.pdf'], ttl_seconds: 600 }, CTX);
    expect(res.isError).toBeFalsy();
    expect(createSpy).toHaveBeenCalledWith('privbin', { ttl_seconds: 600 }, CTX.userToken, 'create_download_session');

    const text = res.content[0].text!;
    expect(text).toContain('dl_secret_token_value');
    expect(text).toContain(`${BASE_URL}/api/v1/download-sessions/files/9/content`);
    expect(text).toContain(`${BASE_URL}/api/v1/download-sessions/archive.zip`);
    expect(text).toContain('curl -fsSL -H "Authorization: Bearer dl_secret_token_value"');
    expect(res.structuredContent?.files).toHaveLength(1);
  });
});

describe('G15-C4 & G15-C5: copy_files_from, inline UTF-8 append, upload limits, sha256 receipts', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('create_entry accepts copy_files_from with omitted files and surfaces sha256', async () => {
    const client = new RecteonClient({ recteonUrl: BASE_URL });
    const createSpy = vi.spyOn(client, 'createEntry').mockResolvedValue({
      id: 1,
      slug: 'copied',
      files: [{ id: 10, filename: 'a.txt', path: 'a.txt', language: 'text', size: 12, sha256: 'sha256_auth_a' }],
      created_at: '2026-12-30T00:00:00Z',
      expires_at: null,
      is_public: true,
    });

    const tool = createEntryTool(client, BASE_URL);
    const res = await tool.handler(
      { summary: 'Copy entry', copy_files_from: { source_slug: 'src-slug', files: ['a.txt'] } },
      CTX,
    );
    expect(res.isError).toBeFalsy();
    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({ copy_files_from: { source_slug: 'src-slug', files: ['a.txt'] } }),
      CTX.userToken,
    );
    expect(res.content[0].text).toContain('sha256: sha256_auth_a');
  });

  it('append_files in remote mode supports inline UTF-8 files + copy_files_from via JSON and rejects paths', async () => {
    const client = new RecteonClient({ recteonUrl: BASE_URL });
    const jsonSpy = vi.spyOn(client, 'appendFilesJson').mockResolvedValue({
      id: 1,
      slug: 'target',
      summary: 'Target',
      tags: [],
      files: [{ id: 11, filename: 'note.md', path: 'note.md', language: 'markdown', size: 5, sha256: 'sha_note' }],
      created_at: '2026-12-30T00:00:00Z',
      expires_at: null,
      is_public: true,
    });

    const tool = appendFilesTool(client, makeConfig('remote'));
    const rejected = await tool.handler({ slug: 'target', paths: ['/etc/passwd'] }, CTX);
    expect(rejected.isError).toBe(true);
    expect(jsonSpy).not.toHaveBeenCalled();

    const ok = await tool.handler(
      {
        slug: 'target',
        files: [{ filename: 'note.md', content: 'hello' }],
        copy_files_from: { source_slug: 'src-entry' },
      },
      CTX,
    );
    expect(ok.isError).toBeFalsy();
    expect(jsonSpy).toHaveBeenCalledWith(
      'target',
      {
        files: [{ filename: 'note.md', content: 'hello' }],
        copy_files_from: { source_slug: 'src-entry' },
      },
      { idempotency_key: undefined },
      CTX.userToken,
      'append_files',
    );
    expect(ok.content[0].text).toContain('sha256: sha_note');
  });

  it('create_upload_session surfaces backend limit discovery fields', async () => {
    const client = new RecteonClient({ recteonUrl: BASE_URL });
    vi.spyOn(client, 'createUploadSession').mockResolvedValue({
      session_id: 5,
      entry_slug: 'up1',
      token_prefix: 'rctn_up_',
      upload_token: 'rctn_up_secret',
      api_upload_url: `${BASE_URL}/api/v1/upload-sessions/files`,
      complete_url: `${BASE_URL}/api/v1/upload-sessions/complete`,
      status: 'active',
      max_requests: 10,
      request_count: 0,
      created_at: '2026-12-30T00:00:00Z',
      expires_at: '2026-12-30T00:10:00Z',
      max_file_size_bytes: 10_485_760,
      max_entry_size_bytes: 52_428_800,
      current_entry_size_bytes: 1_024,
      remaining_entry_size_bytes: 52_427_776,
    });

    const tool = createUploadSessionTool(client, BASE_URL);
    const res = await tool.handler({ slug: 'up1' }, CTX);
    expect(res.isError).toBeFalsy();
    const text = res.content[0].text!;
    expect(text).toContain('Max File Size Bytes: 10485760');
    expect(text).toContain('Max Entry Size Bytes: 52428800');
    expect(text).toContain('Current Entry Size Bytes: 1024');
    expect(text).toContain('Remaining Entry Size Bytes: 52427776');
  });
});
