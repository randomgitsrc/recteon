// @contract: G16-C4
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import { RecteonClient } from '../src/client.js';
import type { ServerConfig } from '../src/config.js';
import { parseEntryRef } from '../src/lib/entryRef.js';
import { getEntryTool } from '../src/tools/getEntry.js';
import { createTools } from '../src/tools/index.js';
import { listThreadsTool } from '../src/tools/listThreads.js';
import { postFeedbackTool } from '../src/tools/postFeedback.js';
import { updateEntryTool } from '../src/tools/updateEntry.js';
import { RecteonApiError, type SessionContext } from '../src/types.js';

const baseConfig: ServerConfig = {
  recteonUrl: 'http://localhost:8080',
  publicUrl: 'https://share.example.com',
  mode: 'remote',
  port: 3001,
  corsOrigins: [],
  allowedPaths: [],
  pathNamespaces: {},
  configSource: 'env',
  configPath: null,
  apiKey: undefined,
  oauthEnabled: false,
  jsonBodyLimit: '10mb',
};

const ctx: SessionContext = {
  userToken: 'rc_live_test_token',
  userId: 42,
  username: 'alice',
};

function makeClient(): RecteonClient {
  return new RecteonClient({ recteonUrl: baseConfig.recteonUrl });
}

describe('G16 entryRef pinned links & ?v=', () => {
  it('parses /r/{entry_uid}/{n} pinned revision URLs', () => {
    const ref = parseEntryRef('https://share.example.com/r/ent_abc123/3', baseConfig);
    expect(ref).toEqual({
      kind: 'url',
      host: 'https://share.example.com',
      slug: '',
      entryUid: 'ent_abc123',
      version: 3,
    });
  });

  it('parses relative /r/{entry_uid}/{n} paths', () => {
    const ref = parseEntryRef('/r/ent_abc123/2', baseConfig);
    expect(ref).toEqual({
      kind: 'url',
      host: 'https://share.example.com',
      slug: '',
      entryUid: 'ent_abc123',
      version: 2,
    });
  });

  it('parses ?v={n} query parameter on standard entry URLs', () => {
    const ref = parseEntryRef('https://share.example.com/demo-slug?v=4', baseConfig);
    expect(ref).toEqual({
      kind: 'url',
      host: 'https://share.example.com',
      slug: 'demo-slug',
      version: 4,
    });
  });
});

describe('G16 get_entry versioned reads & history', () => {
  it('resolves /r/{entry_uid}/{n} pinned URLs and returns G16 metadata', async () => {
    const client = makeClient();
    const resolveSpy = vi.spyOn(client, 'resolvePinnedRevision').mockResolvedValue({
      id: 1,
      slug: 'report-slug',
      summary: 'Q1 Report',
      tags: ['q1'],
      files: [{ id: 10, filename: 'report.md', path: 'report.md', language: 'markdown', size: 12 }],
      created_at: '2027-01-01T00:00:00Z',
      expires_at: null,
      is_public: false,
      entry_uid: 'ent_xyz',
      head_version: 5,
      resolved_version: 2,
      is_historical: true,
      audience_generation: 3,
      team_history_start_version: 2,
      pinned_url: '/r/ent_xyz/2',
    });
    const rawSpy = vi.spyOn(client, 'fetchEntryRawAuthenticated').mockResolvedValue({
      slug: 'report-slug',
      summary: 'Q1 Report',
      tags: ['q1'],
      created_at: '2027-01-01T00:00:00Z',
      is_public: false,
      file_count: 1,
      total_size_bytes: 12,
      raw_url: 'http://localhost:8080/api/v1/entries/report-slug/raw?v=2',
      entry_uid: 'ent_xyz',
      head_version: 5,
      resolved_version: 2,
      is_historical: true,
      audience_generation: 3,
      pinned_url: '/r/ent_xyz/2',
      files: [
        {
          id: 10,
          filename: 'report.md',
          path: 'report.md',
          language: 'markdown',
          is_binary: false,
          is_primary: true,
          size: 12,
          line_count: 1,
          content: 'v2 contents\n',
          content_encoding: 'utf-8',
          file_url: null,
          sha256: 'abc',
        },
      ],
    });

    const tool = getEntryTool(client, baseConfig);
    const result = await tool.handler(
      { ref: 'https://share.example.com/r/ent_xyz/2' },
      ctx,
    );
    expect(result.isError).toBeUndefined();
    expect(resolveSpy).toHaveBeenCalledWith('ent_xyz', 2, expect.objectContaining({ userToken: ctx.userToken }));
    expect(rawSpy).toHaveBeenCalledWith('report-slug', ctx.userToken, expect.objectContaining({ version: 2 }));

    const payload = JSON.parse(result.content[0].text!);
    expect(payload.entry_uid).toBe('ent_xyz');
    expect(payload.head_version).toBe(5);
    expect(payload.resolved_version).toBe(2);
    expect(payload.is_historical).toBe(true);
    expect(payload.audience_generation).toBe(3);
    expect(payload.team_history_start_version).toBe(2);
    expect(payload.pinned_url).toBe('/r/ent_xyz/2');
  });

  it('passes version and fetches revision history when include_history=true', async () => {
    const client = makeClient();
    const rawSpy = vi.spyOn(client, 'fetchEntryRawAuthenticated').mockResolvedValue({
      slug: 'spec-doc',
      summary: 'Spec',
      tags: [],
      created_at: '2027-01-01T00:00:00Z',
      is_public: false,
      file_count: 1,
      total_size_bytes: 5,
      raw_url: 'http://localhost:8080/api/v1/entries/spec-doc/raw?v=1',
      entry_uid: 'ent_spec',
      head_version: 2,
      resolved_version: 1,
      is_historical: true,
      audience_generation: 1,
      pinned_url: '/r/ent_spec/1',
      files: [
        {
          id: 1,
          filename: 'spec.md',
          path: 'spec.md',
          language: 'markdown',
          is_binary: false,
          size: 5,
          content: 'hello',
          content_encoding: 'utf-8',
          file_url: null,
          sha256: 'sha1',
        },
      ],
    });
    const historySpy = vi.spyOn(client, 'listRevisions').mockResolvedValue({
      entry_uid: 'ent_spec',
      slug: 'spec-doc',
      head_version: 2,
      audience_generation: 1,
      team_history_start_version: 1,
      visible_from_version: 1,
      total: 2,
      limit: 50,
      offset: 0,
      items: [
        {
          entry_uid: 'ent_spec',
          slug: 'spec-doc',
          version: 2,
          parent_version: 1,
          message: 'Second',
          file_count: 1,
          total_size: 10,
          pinned_url: '/r/ent_spec/2',
        },
        {
          entry_uid: 'ent_spec',
          slug: 'spec-doc',
          version: 1,
          parent_version: null,
          message: 'Initial',
          file_count: 1,
          total_size: 5,
          pinned_url: '/r/ent_spec/1',
        },
      ],
    });

    const tool = getEntryTool(client, baseConfig);
    const result = await tool.handler(
      { ref: 'spec-doc', version: 1, include_history: true },
      ctx,
    );
    expect(result.isError).toBeUndefined();
    expect(rawSpy).toHaveBeenCalledWith('spec-doc', ctx.userToken, expect.objectContaining({ version: 1 }));
    expect(historySpy).toHaveBeenCalledWith('spec-doc', ctx.userToken);

    const payload = JSON.parse(result.content[0].text!);
    expect(payload.history.total).toBe(2);
    expect(payload.history.items).toHaveLength(2);
    expect(payload.team_history_start_version).toBe(1);
  });
});

describe('G16 update_entry', () => {
  it('commits a JSON revision and forwards Idempotency-Key & If-Match headers', async () => {
    const client = makeClient();
    const createRevSpy = vi.spyOn(client, 'createRevision').mockResolvedValue({
      entry_uid: 'ent_1',
      slug: 'my-entry',
      version: 3,
      parent_version: 2,
      head_version: 3,
      manifest_sha256: 'msha',
      primary_path: 'README.md',
      status: 'committed',
      is_replayed: false,
      pinned_url: '/r/ent_1/3',
      files: [],
    });

    const tool = updateEntryTool(client, baseConfig);
    const result = await tool.handler(
      {
        slug: 'my-entry',
        base_version: 2,
        if_match: '"v2"',
        idempotency_key: 'idem-rev-3',
        message: 'Update README',
        upserts: [{ path: 'README.md', content: '# Updated' }],
        renames: [{ from: 'old.md', to: 'new.md' }],
        remove_paths: ['obsolete.txt'],
        primary_file: 'README.md',
      },
      ctx,
    );

    expect(result.isError).toBeUndefined();
    expect(createRevSpy).toHaveBeenCalledWith(
      'my-entry',
      expect.objectContaining({
        base_version: 2,
        idempotency_key: 'idem-rev-3',
        change_summary: 'Update README',
        primary_path: 'README.md',
        upsert_files: [{ path: 'README.md', content: '# Updated' }],
        renames: [{ from: 'old.md', to: 'new.md' }],
        remove_paths: ['obsolete.txt'],
      }),
      { if_match: '"v2"', idempotency_key: 'idem-rev-3' },
      ctx.userToken,
      'update_entry',
    );
    const payload = JSON.parse(result.content[0].text!);
    expect(payload.version).toBe(3);
    expect(payload.pinned_full_url).toBe('https://share.example.com/r/ent_1/3');
  });

  it('supports restore_from_version and rejects mixing restore with file edits', async () => {
    const client = makeClient();
    const createRevSpy = vi.spyOn(client, 'createRevision').mockResolvedValue({
      entry_uid: 'ent_1',
      slug: 'my-entry',
      version: 4,
      parent_version: 3,
      head_version: 4,
      manifest_sha256: 'msha4',
      primary_path: 'README.md',
      status: 'committed',
      restored_from_version: 1,
      pinned_url: '/r/ent_1/4',
      files: [],
    });

    const tool = updateEntryTool(client, baseConfig);
    const bad = await tool.handler(
      {
        slug: 'my-entry',
        base_version: 3,
        restore_from_version: 1,
        upserts: [{ path: 'x.md', content: 'oops' }],
      },
      ctx,
    );
    expect(bad.isError).toBe(true);
    expect(createRevSpy).not.toHaveBeenCalled();

    const ok = await tool.handler(
      {
        slug: 'my-entry',
        base_version: 3,
        restore_from_version: 1,
        message: 'Restore v1',
      },
      ctx,
    );
    expect(ok.isError).toBeUndefined();
    expect(createRevSpy).toHaveBeenCalledWith(
      'my-entry',
      expect.objectContaining({ base_version: 3, restore_from_version: 1 }),
      {},
      ctx.userToken,
      'update_entry',
    );
  });

  it('returns structured 428 error when base_version and if_match are missing', async () => {
    const client = makeClient();
    const tool = updateEntryTool(client, baseConfig);
    const res = await tool.handler(
      { slug: 'my-entry', upserts: [{ path: 'a.txt', content: 'hi' }] },
      ctx,
    );
    expect(res.isError).toBe(true);
    expect(res.structuredContent?.status).toBe(428);
    expect(res.structuredContent?.error).toBe('PRECONDITION_REQUIRED');
    expect(typeof res.structuredContent?.recovery).toBe('string');
  });

  it('surfaces structured 409/412 conflict errors with current_version and recovery hint', async () => {
    const client = makeClient();
    vi.spyOn(client, 'createRevision')
      .mockRejectedValueOnce(
        new RecteonApiError(409, 'stale', {
          errorCode: 'STALE_VERSION',
          details: { current_version: 5 },
          body: { error: 'STALE_VERSION', message: 'Expected v2, head is v5', current_version: 5 },
        }),
      )
      .mockRejectedValueOnce(
        new RecteonApiError(412, 'precondition failed', {
          errorCode: 'IF_MATCH_MISMATCH',
          details: { current_version: 6 },
          body: { error: 'IF_MATCH_MISMATCH', message: 'ETag mismatch', current_version: 6 },
        }),
      );

    const tool = updateEntryTool(client, baseConfig);
    const r409 = await tool.handler(
      { slug: 'my-entry', base_version: 2, upserts: [{ path: 'a.txt', content: 'x' }] },
      ctx,
    );
    expect(r409.isError).toBe(true);
    expect(r409.structuredContent?.status).toBe(409);
    expect(r409.structuredContent?.current_version).toBe(5);
    expect(String(r409.structuredContent?.recovery)).toContain('current_version=5');

    const r412 = await tool.handler(
      { slug: 'my-entry', base_version: 2, if_match: '"v2"', upserts: [{ path: 'a.txt', content: 'x' }] },
      ctx,
    );
    expect(r412.isError).toBe(true);
    expect(r412.structuredContent?.status).toBe(412);
    expect(r412.structuredContent?.current_version).toBe(6);
  });

  it('enforces remote-mode safety boundary by rejecting local_path reads', async () => {
    const client = makeClient();
    const multipartSpy = vi.spyOn(client, 'createRevisionMultipart');
    const jsonSpy = vi.spyOn(client, 'createRevision');
    const tool = updateEntryTool(client, { ...baseConfig, mode: 'remote' });

    const res = await tool.handler(
      {
        slug: 'my-entry',
        base_version: 1,
        upserts: [{ path: 'secret.txt', local_path: '/etc/passwd' }],
      },
      ctx,
    );
    expect(res.isError).toBe(true);
    expect(res.structuredContent?.error).toBe('REMOTE_LOCAL_PATH_FORBIDDEN');
    expect(multipartSpy).not.toHaveBeenCalled();
    expect(jsonSpy).not.toHaveBeenCalled();
  });

  it('sends multipart named parts matching manifest.upsert_files[i].part in local mode', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'g16-multipart-'));
    try {
      const localFile = join(dir, 'note.md');
      writeFileSync(localFile, '# Hello from local disk\n', 'utf-8');

      let capturedForm: FormData | undefined;
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => {
        capturedForm = init?.body as FormData;
        return new Response(
          JSON.stringify({
            entry_uid: 'ent_local',
            slug: 'my-entry',
            version: 2,
            parent_version: 1,
            head_version: 2,
            manifest_sha256: 'msha2',
            primary_path: 'docs/note.md',
            status: 'committed',
            is_replayed: false,
            pinned_url: '/r/ent_local/2',
            files: [],
          }),
          { status: 201, headers: { 'content-type': 'application/json' } },
        );
      });

      const client = makeClient();
      const tool = updateEntryTool(client, {
        ...baseConfig,
        mode: 'local',
        allowedPaths: [dir],
      });

      const res = await tool.handler(
        {
          slug: 'my-entry',
          base_version: 1,
          upserts: [{ path: 'docs/note.md', local_path: localFile }],
        },
        ctx,
      );

      expect(res.isError).toBeUndefined();
      expect(fetchSpy).toHaveBeenCalledTimes(1);
      expect(capturedForm).toBeInstanceOf(FormData);

      const manifestRaw = capturedForm!.get('manifest');
      expect(typeof manifestRaw).toBe('string');
      const manifest = JSON.parse(manifestRaw as string);
      expect(manifest.upsert_files).toHaveLength(1);
      const partName = manifest.upsert_files[0].part;
      expect(partName).toBe('file_0');

      const uploadedPart = capturedForm!.get(partName);
      expect(uploadedPart).toBeInstanceOf(Blob);
      expect(await (uploadedPart as Blob).text()).toBe('# Hello from local disk\n');
      expect(capturedForm!.get('files')).toBeNull();
      fetchSpy.mockRestore();
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});

describe('G16 list_threads', () => {
  it('returns threads, anchors, untrusted content metadata, and cursor pagination fields', async () => {
    const client = makeClient();
    const listSpy = vi.spyOn(client, 'listThreads').mockResolvedValue({
      entry_uid: 'ent_1',
      slug: 'my-entry',
      head_version: 2,
      audience_generation: 1,
      cursor: 'g1:e0',
      next_cursor: 'g1:e10',
      has_more: true,
      items: [
        {
          id: 7,
          entry_id: 1,
          audience_generation: 1,
          target_version: 2,
          anchor_type: 'text_line_range',
          file_path: 'README.md',
          file_sha256: 'abc',
          anchor: { start_line: 1, end_line: 2, quote_preview: 'hi' },
          anchor_state: 'unchanged',
          status: 'open',
          created_by: 42,
          author: 'alice',
          created_by_auth_type: 'api_key',
          created_at: '2027-01-01T00:00:00Z',
          updated_at: '2027-01-01T00:00:00Z',
          resolved_at: null,
          resolved_by: null,
          resolved_by_author: null,
          latest_event_id: 10,
          event_count: 1,
          events: [
            {
              id: 10,
              thread_id: 7,
              event_type: 'comment',
              body: '<b>hi</b>',
              body_safe: '&lt;b&gt;hi&lt;/b&gt;',
              content_trust: 'untrusted_user_content',
              created_by: 42,
              author: 'alice',
              created_by_auth_type: 'api_key',
              created_at: '2027-01-01T00:00:00Z',
              referenced_version: null,
              attachment_ref: null,
              attachment_mode: null,
            },
          ],
        },
      ],
      events: [],
    });

    const tool = listThreadsTool(client, baseConfig);
    const res = await tool.handler(
      { slug: 'my-entry', cursor: 'g1:e0', status: 'all', version: 2, limit: 10 },
      ctx,
    );
    expect(res.isError).toBeUndefined();
    expect(listSpy).toHaveBeenCalledWith(
      'my-entry',
      ctx.userToken,
      { cursor: 'g1:e0', status: 'all', version: 2, include_events: true, limit: 10 },
      'list_threads',
    );
    expect(res.structuredContent?.next_cursor).toBe('g1:e10');
    expect(res.structuredContent?.has_more).toBe(true);
    const items = res.structuredContent?.items as Array<{ events: Array<{ body_safe: string; content_trust: string }> }>;
    expect(items[0].events[0].body_safe).toBe('&lt;b&gt;hi&lt;/b&gt;');
    expect(items[0].events[0].content_trust).toBe('untrusted_user_content');
  });

  it('surfaces CURSOR_EXPIRED with requires_resync: true', async () => {
    const client = makeClient();
    vi.spyOn(client, 'listThreads').mockRejectedValue(
      new RecteonApiError(409, 'cursor expired', {
        errorCode: 'CURSOR_EXPIRED',
        details: { requires_resync: true, cursor_generation: 1, audience_generation: 2 },
        body: { error: 'CURSOR_EXPIRED', message: 'Cursor invalidated' },
      }),
    );

    const tool = listThreadsTool(client, baseConfig);
    const res = await tool.handler({ slug: 'my-entry', cursor: 'g1:e5' }, ctx);
    expect(res.isError).toBe(true);
    expect(res.structuredContent?.error).toBe('CURSOR_EXPIRED');
    expect(res.structuredContent?.requires_resync).toBe(true);
  });
});

describe('G16 post_feedback', () => {
  const sampleThread = {
    id: 9,
    entry_id: 1,
    audience_generation: 1,
    target_version: 2,
    anchor_type: 'text_line_range' as const,
    file_path: 'src/index.ts',
    file_sha256: 'sha',
    anchor: { start_line: 3, end_line: 5 },
    anchor_state: 'unchanged' as const,
    status: 'open' as const,
    created_by: 42,
    author: 'alice',
    created_by_auth_type: 'api_key',
    created_at: '2027-01-01T00:00:00Z',
    updated_at: '2027-01-01T00:00:00Z',
    resolved_at: null,
    resolved_by: null,
    resolved_by_author: null,
    latest_event_id: 1,
    event_count: 1,
  };

  const sampleEvent = {
    id: 1,
    thread_id: 9,
    event_type: 'comment' as const,
    body: 'Check this',
    body_safe: 'Check this',
    content_trust: 'untrusted_user_content',
    created_by: 42,
    author: 'alice',
    created_by_auth_type: 'api_key',
    created_at: '2027-01-01T00:00:00Z',
    referenced_version: null,
    attachment_ref: null,
    attachment_mode: null,
  };

  it('creates text_line_range and image_rect threads', async () => {
    const client = makeClient();
    const createSpy = vi.spyOn(client, 'createThread').mockResolvedValue({
      thread: sampleThread,
      event: sampleEvent,
      is_replayed: false,
    });
    const tool = postFeedbackTool(client, baseConfig);

    const r1 = await tool.handler(
      {
        slug: 'my-entry',
        anchor_type: 'text_line_range',
        file_path: 'src/index.ts',
        anchor: { start_line: 3, end_line: 5, quote: 'const x' },
        target_version: 2,
        body: 'Check this',
        idempotency_key: 'fb-1',
      },
      ctx,
    );
    expect(r1.isError).toBeUndefined();
    expect(createSpy).toHaveBeenCalledWith(
      'my-entry',
      expect.objectContaining({
        anchor_type: 'text_line_range',
        file_path: 'src/index.ts',
        target_version: 2,
        anchor: { start_line: 3, end_line: 5, quote: 'const x' },
      }),
      { idempotency_key: 'fb-1' },
      ctx.userToken,
      'post_feedback',
    );

    const r2 = await tool.handler(
      {
        slug: 'my-entry',
        anchor_type: 'image_rect',
        file_path: 'shot.png',
        anchor: { x: 0.1, y: 0.2, w: 0.3, h: 0.4 },
        body: 'Alignment off',
      },
      ctx,
    );
    expect(r2.isError).toBeUndefined();
    expect(createSpy).toHaveBeenLastCalledWith(
      'my-entry',
      expect.objectContaining({
        anchor_type: 'image_rect',
        file_path: 'shot.png',
        anchor: { x: 0.1, y: 0.2, w: 0.3, h: 0.4 },
      }),
      undefined,
      ctx.userToken,
      'post_feedback',
    );
  });

  it('appends reply/resolve/reopen events on existing threads', async () => {
    const client = makeClient();
    const evSpy = vi.spyOn(client, 'createThreadEvent').mockResolvedValue({
      thread: { ...sampleThread, status: 'resolved' },
      event: { ...sampleEvent, id: 2, event_type: 'resolve', body: '' },
      is_replayed: false,
    });
    const tool = postFeedbackTool(client, baseConfig);

    for (const evType of ['reply', 'resolve', 'reopen'] as const) {
      const res = await tool.handler(
        { slug: 'my-entry', thread_id: 9, event_type: evType, body: evType === 'reply' ? 'Done' : '' },
        ctx,
      );
      expect(res.isError).toBeUndefined();
      expect(evSpy).toHaveBeenLastCalledWith(
        'my-entry',
        9,
        expect.objectContaining({ event_type: evType }),
        undefined,
        ctx.userToken,
        'post_feedback',
      );
    }
  });

  it('maps 401/403 (missing comment scope), 409, and 422 errors cleanly', async () => {
    const client = makeClient();
    vi.spyOn(client, 'createThread')
      .mockRejectedValueOnce(new RecteonApiError(401, 'unauthorized'))
      .mockRejectedValueOnce(new RecteonApiError(403, 'forbidden'))
      .mockRejectedValueOnce(
        new RecteonApiError(409, 'idem conflict', { errorCode: 'IDEMPOTENCY_CONFLICT' }),
      )
      .mockRejectedValueOnce(new RecteonApiError(422, 'Unsafe URI scheme in attachment_ref'));

    const tool = postFeedbackTool(client, baseConfig);
    const r401 = await tool.handler({ slug: 'my-entry', body: 'hi' }, ctx);
    expect(r401.isError).toBe(true);
    expect(r401.structuredContent?.status).toBe(401);

    const r403 = await tool.handler({ slug: 'my-entry', body: 'hi' }, ctx);
    expect(r403.isError).toBe(true);
    expect(r403.structuredContent?.status).toBe(403);
    expect(r403.structuredContent?.required_scope).toBe('comment');

    const r409 = await tool.handler({ slug: 'my-entry', body: 'hi', idempotency_key: 'dup' }, ctx);
    expect(r409.isError).toBe(true);
    expect(r409.structuredContent?.status).toBe(409);
    expect(r409.structuredContent?.error).toBe('IDEMPOTENCY_CONFLICT');

    const r422 = await tool.handler({ slug: 'my-entry', body: 'hi', attachment_ref: 'javascript:alert(1)' }, ctx);
    expect(r422.isError).toBe(true);
    expect(r422.structuredContent?.status).toBe(422);
  });

  it('registers update_entry, list_threads, and post_feedback in both local and remote modes', () => {
    const client = makeClient();
    const remoteNames = createTools(client, { ...baseConfig, mode: 'remote' }).map((t) => t.name);
    const localNames = createTools(client, { ...baseConfig, mode: 'local' }).map((t) => t.name);
    for (const name of ['get_entry', 'update_entry', 'list_threads', 'post_feedback']) {
      expect(remoteNames).toContain(name);
      expect(localNames).toContain(name);
    }
  });
});

describe('G16 Agent Ergonomics Redesign (pinned URLs, shorthands, files alias)', () => {
  it('update_entry accepts files alias identically to upserts', async () => {
    const client = makeClient();
    const createRevSpy = vi.spyOn(client, 'createRevision').mockResolvedValue({
      entry_uid: 'ent_alias',
      slug: 'my-entry',
      version: 2,
      parent_version: 1,
      head_version: 2,
      manifest_sha256: 'msha_alias',
      primary_path: 'notes.md',
      status: 'committed',
      is_replayed: false,
      pinned_url: '/r/ent_alias/2',
      files: [],
    });

    const tool = updateEntryTool(client, baseConfig);
    const res = await tool.handler(
      {
        slug: 'my-entry',
        base_version: 1,
        message: 'Use files alias',
        files: [{ path: 'notes.md', content: '# Updated via files' }],
      },
      ctx,
    );

    expect(res.isError).toBeUndefined();
    expect(createRevSpy).toHaveBeenCalledWith(
      'my-entry',
      expect.objectContaining({
        base_version: 1,
        change_summary: 'Use files alias',
        upsert_files: [{ path: 'notes.md', content: '# Updated via files' }],
      }),
      {},
      ctx.userToken,
      'update_entry',
    );
  });

  it('list_threads resolves pinned /r/{entry_uid}/{n} URLs and defaults version to n', async () => {
    const client = makeClient();
    const resolveSpy = vi.spyOn(client, 'resolvePinnedRevision').mockResolvedValue({
      id: 1,
      slug: 'pinned-entry',
      summary: 'Pinned',
      tags: [],
      files: [],
      created_at: '2027-01-01T00:00:00Z',
      expires_at: null,
      is_public: false,
      entry_uid: 'ent_pin1',
      head_version: 4,
      resolved_version: 2,
      is_historical: true,
      audience_generation: 1,
      team_history_start_version: 1,
      pinned_url: '/r/ent_pin1/2',
    });
    const listSpy = vi.spyOn(client, 'listThreads').mockResolvedValue({
      entry_uid: 'ent_pin1',
      slug: 'pinned-entry',
      head_version: 4,
      audience_generation: 1,
      cursor: null,
      next_cursor: 'g1:e0',
      has_more: false,
      items: [],
      events: [],
    });

    const tool = listThreadsTool(client, baseConfig);
    const res = await tool.handler(
      { ref: 'https://share.example.com/r/ent_pin1/2' },
      ctx,
    );

    expect(res.isError).toBeUndefined();
    expect(resolveSpy).toHaveBeenCalledWith('ent_pin1', 2, {
      userToken: ctx.userToken,
      mcpToolName: 'list_threads',
    });
    expect(listSpy).toHaveBeenCalledWith(
      'pinned-entry',
      ctx.userToken,
      expect.objectContaining({ version: 2, include_events: true }),
      'list_threads',
    );
  });

  it('post_feedback resolves pinned /r/{entry_uid}/{n} URLs and supports start_line / image_rect shorthands with auto anchor_type', async () => {
    const client = makeClient();
    const resolveSpy = vi.spyOn(client, 'resolvePinnedRevision').mockResolvedValue({
      id: 1,
      slug: 'pinned-entry',
      summary: 'Pinned',
      tags: [],
      files: [],
      created_at: '2027-01-01T00:00:00Z',
      expires_at: null,
      is_public: false,
      entry_uid: 'ent_pin2',
      head_version: 5,
      resolved_version: 3,
      is_historical: true,
      audience_generation: 1,
      team_history_start_version: 1,
      pinned_url: '/r/ent_pin2/3',
    });
    const createSpy = vi.spyOn(client, 'createThread').mockResolvedValue({
      thread: {
        id: 11,
        entry_id: 1,
        audience_generation: 1,
        target_version: 3,
        anchor_type: 'text_line_range',
        file_path: 'app.ts',
        file_sha256: 'sha',
        anchor: { start_line: 10, end_line: 14, quote: 'foo()' },
        anchor_state: 'unchanged',
        status: 'open',
        created_by: 42,
        author: 'alice',
        created_by_auth_type: 'api_key',
        created_at: '2027-01-01T00:00:00Z',
        updated_at: '2027-01-01T00:00:00Z',
        resolved_at: null,
        resolved_by: null,
        resolved_by_author: null,
        latest_event_id: 1,
        event_count: 1,
      },
      event: {
        id: 1,
        thread_id: 11,
        event_type: 'comment',
        body: 'Check line 10-14',
        body_safe: 'Check line 10-14',
        content_trust: 'untrusted_user_content',
        created_by: 42,
        author: 'alice',
        created_by_auth_type: 'api_key',
        created_at: '2027-01-01T00:00:00Z',
        referenced_version: null,
        attachment_ref: null,
        attachment_mode: null,
      },
      is_replayed: false,
    });

    const tool = postFeedbackTool(client, baseConfig);

    // 1. Pinned URL + start_line/end_line/quote shorthand -> infers text_line_range & target_version=3
    const rLine = await tool.handler(
      {
        ref: 'https://share.example.com/r/ent_pin2/3',
        file_path: 'app.ts',
        start_line: 10,
        end_line: 14,
        quote: 'foo()',
        body: 'Check line 10-14',
      },
      ctx,
    );
    expect(rLine.isError).toBeUndefined();
    expect(resolveSpy).toHaveBeenCalledWith('ent_pin2', 3, {
      userToken: ctx.userToken,
      mcpToolName: 'post_feedback',
    });
    expect(createSpy).toHaveBeenNthCalledWith(
      1,
      'pinned-entry',
      expect.objectContaining({
        target_version: 3,
        anchor_type: 'text_line_range',
        file_path: 'app.ts',
        anchor: { start_line: 10, end_line: 14, quote: 'foo()' },
      }),
      undefined,
      ctx.userToken,
      'post_feedback',
    );

    // 2. image_rect shorthand -> infers image_rect
    const rRect = await tool.handler(
      {
        slug: 'pinned-entry',
        file_path: 'ui.png',
        image_rect: { x: 0.1, y: 0.2, w: 0.4, h: 0.3 },
        body: 'Button misaligned',
      },
      ctx,
    );
    expect(rRect.isError).toBeUndefined();
    expect(createSpy).toHaveBeenNthCalledWith(
      2,
      'pinned-entry',
      expect.objectContaining({
        anchor_type: 'image_rect',
        file_path: 'ui.png',
        anchor: { x: 0.1, y: 0.2, w: 0.4, h: 0.3 },
      }),
      undefined,
      ctx.userToken,
      'post_feedback',
    );

    // 3. file_path only -> infers file
    const rFile = await tool.handler(
      {
        slug: 'pinned-entry',
        file_path: 'README.md',
        body: 'General file note',
      },
      ctx,
    );
    expect(rFile.isError).toBeUndefined();
    expect(createSpy).toHaveBeenNthCalledWith(
      3,
      'pinned-entry',
      expect.objectContaining({
        anchor_type: 'file',
        file_path: 'README.md',
      }),
      undefined,
      ctx.userToken,
      'post_feedback',
    );
  });
});
