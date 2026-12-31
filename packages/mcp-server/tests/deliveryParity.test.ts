import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { promises as fs } from 'fs';
import * as path from 'path';
import * as os from 'os';
import * as crypto from 'crypto';
import { createTools, appendFilesTool, publishFilesTool, createEntryTool, getEntryTool } from '../src/tools/index.js';
import type { RecteonClient } from '../src/client.js';
import type { ServerConfig } from '../src/config.js';
import type { SessionContext } from '../src/types.js';

function makeConfig(mode: 'local' | 'remote', allowedPaths: string[] = []): ServerConfig {
  return {
    recteonUrl: 'http://localhost:8080',
    publicUrl: 'http://localhost:8080',
    port: 33333,
    host: '127.0.0.1',
    corsOrigins: ['*'],
    mode,
    allowedPaths,
    trustAllPaths: false,
    logLevel: 'silent',
    oauthEnabled: false,
  };
}

const ctx: SessionContext = {
  userToken: 'rc_live_test_token',
  userId: 1,
  username: 'alice',
};

describe('Dual-mode tool parity & delivery hardening', () => {
  let tmpDir: string;

  beforeEach(async () => {
    tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), 'rc-parity-test-'));
  });

  afterEach(async () => {
    await fs.rm(tmpDir, { recursive: true, force: true });
  });

  it('exposes create_entry, create_upload_session, create_download_session & append_files in both modes, and publish_files only in local mode', () => {
    const mockClient = { getBaseUrl: () => 'http://localhost:8080' } as unknown as RecteonClient;
    const localTools = createTools(mockClient, makeConfig('local', [tmpDir]));
    const remoteTools = createTools(mockClient, makeConfig('remote'));
    const localNames = localTools.map((t) => t.name);
    const remoteNames = remoteTools.map((t) => t.name);

    expect(localNames).toContain('publish_files');
    expect(localNames).toContain('append_files');
    expect(localNames).toContain('create_entry');
    expect(localNames).toContain('create_upload_session');
    expect(localNames).toContain('create_download_session');

    expect(remoteNames).toContain('create_entry');
    expect(remoteNames).toContain('create_upload_session');
    expect(remoteNames).toContain('create_download_session');
    expect(remoteNames).toContain('append_files');
    expect(remoteNames).not.toContain('publish_files');

    const remoteAppend = remoteTools.find((t) => t.name === 'append_files');
    const props = (remoteAppend?.inputSchema as { properties?: Record<string, unknown> })?.properties ?? {};
    expect(props).not.toHaveProperty('paths');
    expect(props).toHaveProperty('files');
    expect(props).toHaveProperty('copy_files_from');
  });

  it('publish_files forwards idempotency_key, preserves paths with base_dir, and reports sha256', async () => {
    await fs.mkdir(path.join(tmpDir, 'dir_a'), { recursive: true });
    await fs.mkdir(path.join(tmpDir, 'dir_b'), { recursive: true });
    const fileA = path.join(tmpDir, 'dir_a', 'same.txt');
    const fileB = path.join(tmpDir, 'dir_b', 'same.txt');
    await fs.writeFile(fileA, 'alpha');
    await fs.writeFile(fileB, 'beta');
    const shaA = crypto.createHash('sha256').update('alpha').digest('hex');
    const shaB = crypto.createHash('sha256').update('beta').digest('hex');

    const createEntry = vi.fn().mockResolvedValue({
      id: 1,
      slug: 'same-name-demo',
      is_public: false,
      created_at: '2026-12-30T00:00:00Z',
      expires_at: null,
      files: [
        { id: 10, filename: 'same.txt', path: 'dir_a/same.txt', language: 'text', size: 5, sha256: shaA, is_primary: true },
        { id: 11, filename: 'same.txt', path: 'dir_b/same.txt', language: 'text', size: 4, sha256: shaB, is_primary: false },
      ],
    });
    const mockClient = { createEntry } as unknown as RecteonClient;
    const tool = publishFilesTool(mockClient, makeConfig('local', [tmpDir]));

    const res = await tool.handler(
      {
        summary: 'Preserve paths test',
        paths: [fileA, fileB],
        preserve_paths: true,
        base_dir: tmpDir,
        idempotency_key: 'idem-pub-1',
      },
      ctx,
    );

    expect(res.isError).toBeFalsy();
    expect(createEntry).toHaveBeenCalledTimes(1);
    const reqArg = createEntry.mock.calls[0][0];
    expect(reqArg.idempotency_key).toBe('idem-pub-1');
    expect(reqArg.files.map((f: { path?: string }) => f.path)).toEqual(['dir_a/same.txt', 'dir_b/same.txt']);
    expect(res.content[0].text).toContain(`sha256: ${shaA}`);
    expect(res.content[0].text).toContain(`sha256: ${shaB}`);
    expect(res.content[0].text).toContain('Add Files URL: http://localhost:8080/same-name-demo?action=upload');
  });

  it('publish_files warns when explicit files span multiple dirs without preserve_paths', async () => {
    await fs.mkdir(path.join(tmpDir, 'a'), { recursive: true });
    await fs.mkdir(path.join(tmpDir, 'b'), { recursive: true });
    const f1 = path.join(tmpDir, 'a', 'one.txt');
    const f2 = path.join(tmpDir, 'b', 'two.txt');
    await fs.writeFile(f1, '1');
    await fs.writeFile(f2, '2');

    const createEntry = vi.fn().mockResolvedValue({
      id: 2,
      slug: 'flat-warn',
      is_public: true,
      created_at: '2026-12-30T00:00:00Z',
      expires_at: null,
      files: [
        { id: 20, filename: 'one.txt', path: 'one.txt', language: 'text', size: 1, sha256: 'abc' },
        { id: 21, filename: 'two.txt', path: 'two.txt', language: 'text', size: 1, sha256: 'def' },
      ],
    });
    const tool = publishFilesTool({ createEntry } as unknown as RecteonClient, makeConfig('local', [tmpDir]));
    const res = await tool.handler({ summary: 'Cross dir', paths: [f1, f2] }, ctx);

    expect(res.isError).toBeFalsy();
    expect(res.content[0].text).toContain('preserve_paths=true');
  });

  it('publish_files fails honestly (isError=true) if any explicit path is missing instead of silently dropping it', async () => {
    const existing = path.join(tmpDir, 'ok.txt');
    await fs.writeFile(existing, 'hello');
    const missing = path.join(tmpDir, 'missing.txt');

    const createEntry = vi.fn();
    const tool = publishFilesTool({ createEntry } as unknown as RecteonClient, makeConfig('local', [tmpDir]));
    const res = await tool.handler({ summary: 'Partial fail', paths: [existing, missing] }, ctx);

    expect(res.isError).toBe(true);
    expect(createEntry).not.toHaveBeenCalled();
    expect(res.content[0].text).toContain('missing.txt');
  });

  it('append_files uploads local files via multipart client.appendFiles with security checks & sha256 receipt', async () => {
    const imgPath = path.join(tmpDir, 'chart.bin');
    const rawBytes = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x00, 0x01, 0x02]);
    await fs.writeFile(imgPath, rawBytes);
    const expectedSha = crypto.createHash('sha256').update(rawBytes).digest('hex');

    const appendFiles = vi.fn().mockResolvedValue({
      id: 3,
      slug: 'existing-slug',
      summary: 'Existing',
      tags: [],
      is_public: false,
      created_at: '2026-12-30T00:00:00Z',
      expires_at: null,
      files: [
        { id: 30, filename: 'index.html', path: 'index.html', language: 'html', size: 20, is_primary: true, sha256: '111' },
        { id: 31, filename: 'chart.bin', path: 'assets/chart.bin', language: 'binary', size: rawBytes.length, is_primary: false, sha256: expectedSha },
      ],
    });
    const tool = appendFilesTool({ appendFiles } as unknown as RecteonClient, makeConfig('local', [tmpDir]));

    const res = await tool.handler(
      {
        slug: 'existing-slug',
        paths: [imgPath],
        path_prefix: 'assets',
        idempotency_key: 'idem-append-1',
      },
      ctx,
    );

    expect(res.isError).toBeFalsy();
    expect(appendFiles).toHaveBeenCalledTimes(1);
    const [slugArg, filesArg, optsArg, tokenArg, toolNameArg] = appendFiles.mock.calls[0];
    expect(slugArg).toBe('existing-slug');
    expect(filesArg).toHaveLength(1);
    expect(filesArg[0].filename).toBe('chart.bin');
    expect(Buffer.compare(filesArg[0].content, rawBytes)).toBe(0);
    expect(optsArg).toEqual({ idempotency_key: 'idem-append-1', path_prefix: 'assets' });
    expect(tokenArg).toBe(ctx.userToken);
    expect(toolNameArg).toBe('append_files');
    expect(res.content[0].text).toContain(`assets/chart.bin`);
    expect(res.content[0].text).toContain(`sha256: ${expectedSha}`);
    expect(res.content[0].text).toContain('Primary: index.html');
  });

  it('append_files rejects sensitive files using shared localFiles security denylist', async () => {
    const secretFile = path.join(tmpDir, '.env');
    await fs.writeFile(secretFile, 'SECRET=1');
    const appendFiles = vi.fn();
    const tool = appendFilesTool({ appendFiles } as unknown as RecteonClient, makeConfig('local', [tmpDir]));

    const res = await tool.handler({ slug: 'existing-slug', paths: [secretFile] }, ctx);
    expect(res.isError).toBe(true);
    expect(appendFiles).not.toHaveBeenCalled();
    expect(res.content[0].text).toContain('敏感文件保护规则');
  });

  it('create_entry receipt and get_entry JSON both expose sha256 (including 0-byte and legacy null)', async () => {
    const zeroSha = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855';
    const mockClient = {
      getBaseUrl: () => 'http://localhost:8080',
      createEntry: vi.fn().mockResolvedValue({
        id: 4,
        slug: 'sha-entry',
        summary: 'SHA check',
        is_public: true,
        created_at: '2026-12-30T00:00:00Z',
        expires_at: null,
        files: [
          { id: 40, filename: 'empty.txt', path: 'empty.txt', language: 'text', size: 0, sha256: zeroSha, is_primary: true },
        ],
      }),
      fetchEntryRawAuthenticated: vi.fn().mockResolvedValue({
        slug: 'sha-entry',
        summary: 'SHA check',
        tags: [],
        created_at: '2026-12-30T00:00:00Z',
        raw_url: 'http://localhost:8080/api/v1/entries/sha-entry/raw',
        files: [
          { id: 40, filename: 'empty.txt', path: 'empty.txt', language: 'text', is_binary: false, size: 0, content: '', content_encoding: 'utf-8', file_url: null, sha256: zeroSha },
          { id: 41, filename: 'legacy.txt', path: 'legacy.txt', language: 'text', is_binary: false, size: 2, content: 'hi', content_encoding: 'utf-8', file_url: null, sha256: null },
        ],
      }),
      getEntry: vi.fn().mockResolvedValue({
        id: 4,
        slug: 'sha-entry',
        summary: 'SHA check',
        tags: [],
        is_public: true,
        created_at: '2026-12-30T00:00:00Z',
        expires_at: null,
        files: [
          { id: 40, filename: 'empty.txt', path: 'empty.txt', language: 'text', size: 0, sha256: zeroSha, is_primary: true },
        ],
      }),
    } as unknown as RecteonClient;

    const ce = createEntryTool(mockClient, 'http://localhost:8080');
    const ceRes = await ce.handler({ summary: 'SHA check', files: [{ filename: 'empty.txt', content: '' }] }, ctx);
    expect(ceRes.isError).toBeFalsy();
    expect(ceRes.content[0].text).toContain(`sha256: ${zeroSha}`);

    const ge = getEntryTool(mockClient, { recteonUrl: 'http://localhost:8080', publicUrl: 'http://localhost:8080' });
    const geRes = await ge.handler({ ref: 'sha-entry' }, ctx);
    expect(geRes.isError).toBeFalsy();
    const parsed = JSON.parse(geRes.content[0].text!);
    expect(parsed.files[0].sha256).toBe(zeroSha);
    expect(parsed.files[1].sha256).toBeNull();
  });
});
