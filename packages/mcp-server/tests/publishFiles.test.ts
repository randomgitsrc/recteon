import { describe, it, expect, beforeAll, afterAll, afterEach, beforeEach, vi } from 'vitest';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { promises as fs } from 'fs';
import * as os from 'os';
import * as path from 'path';
import { RecteonClient } from '../src/client.js';
import { createTools } from '../src/tools/index.js';
import { createMCPServer, sessionContext } from '../src/server.js';
import { publishFilesTool, translatePath } from '../src/tools/publishFiles.js';
import { createEntryTool } from '../src/tools/createEntry.js';
import { expandHome } from '../src/config/merge.js';
import type { ServerConfig } from '../src/config.js';
import type { SessionContext as BaseSessionContext } from '../src/types.js';

type SessionContext = BaseSessionContext;

type ServerConfigWithNamespaces = ServerConfig & {
  pathNamespaces: Record<string, Record<string, string>>;
};

const mockServer = setupServer();
beforeAll(() => mockServer.listen());
afterEach(() => mockServer.resetHandlers());
afterAll(() => mockServer.close());

const client = new RecteonClient({ recteonUrl: 'http://localhost:8080' });

const ctx: SessionContext = { userToken: 'rc_live_test', userId: 1, username: 'alice' };

function makeConfig(
  mode: 'local' | 'remote',
  allowedPaths: string[] = [],
  trustAllPaths = false,
  pathNamespaces: Record<string, Record<string, string>> = {}
): ServerConfigWithNamespaces {
  return {
    recteonUrl: 'http://localhost:8080',
    publicUrl: 'http://localhost:8080',
    port: 33333,
    host: '0.0.0.0',
    corsOrigins: ['*'],
    logLevel: 'info',
    mode,
    allowedPaths,
    trustAllPaths,
    pathNamespaces,
  };
}

// ─── 工具策略：local/remote 暴露不同工具集 ──────────────────────────────────
describe('工具策略（按模式区分）', () => {
  it('remote 模式：暴露 create_entry，不暴露 publish_files', () => {
    const tools = createTools(client, makeConfig('remote'));
    const names = tools.map((t) => t.name);
    expect(names).toContain('create_entry');
    expect(names).not.toContain('publish_files');
    expect(names).toContain('get_entry');
    expect(names).toContain('list_entries');
    expect(names).toContain('delete_entry');
  });

  it('local 模式：暴露 publish_files、append_files 以及 create_entry / create_upload_session', () => {
    const tools = createTools(client, makeConfig('local', ['/tmp']));
    const names = tools.map((t) => t.name);
    expect(names).toContain('publish_files');
    expect(names).toContain('append_files');
    expect(names).toContain('create_entry');
    expect(names).toContain('create_upload_session');
    expect(names).toContain('get_entry');
    expect(names).toContain('list_entries');
    expect(names).toContain('delete_entry');
  });
});

// ─── publish_files 工具 ─────────────────────────────────────────────────────
describe('publish_files', () => {
  let tmpDir: string;

  beforeEach(async () => {
    tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), 'pv-publish-test-'));
  });

  afterEach(async () => {
    await fs.rm(tmpDir, { recursive: true, force: true });
  });

  function mockCreateEntry() {
    mockServer.use(
      http.post('http://localhost:8080/api/v1/entries', async ({ request }) => {
        const body = (await request.json()) as { files: Array<{ filename: string }>; is_public?: boolean };
        return HttpResponse.json({
          id: 1,
          slug: 'pub-test',
          summary: 'Test',
          tags: [],
          files: body.files.map((f, i) => ({
            id: i + 1, filename: f.filename, path: null, language: 'text', size: 10,
          })),
          created_at: '2026-01-01T00:00:00Z',
          expires_at: null,
          is_public: body.is_public ?? false,
        });
      })
    );
  }

  it('发布单个文件', async () => {
    const file = path.join(tmpDir, 'main.py');
    await fs.writeFile(file, 'print("hello")');
    mockCreateEntry();

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'Test', paths: [file] }, ctx);

    expect(result.isError).toBeFalsy();
    expect(result.content[0].text).toContain('已发布 1 个文件');
    expect(result.content[0].text).toContain('pub-test');
  });

  it('递归扫描目录', async () => {
    await fs.mkdir(path.join(tmpDir, 'src'));
    await fs.writeFile(path.join(tmpDir, 'src', 'a.py'), 'a');
    await fs.writeFile(path.join(tmpDir, 'src', 'b.py'), 'b');
    await fs.writeFile(path.join(tmpDir, 'README.md'), '# readme');
    mockCreateEntry();

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'Dir', paths: [tmpDir] }, ctx);

    expect(result.content[0].text).toContain('已发布 3 个文件');
  });

  it('跳过构建目录（node_modules 等）', async () => {
    await fs.mkdir(path.join(tmpDir, 'node_modules'));
    await fs.writeFile(path.join(tmpDir, 'node_modules', 'junk.js'), 'junk');
    await fs.writeFile(path.join(tmpDir, 'app.js'), 'app');
    mockCreateEntry();

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'Skip', paths: [tmpDir] }, ctx);

    expect(result.content[0].text).toContain('已发布 1 个文件');
    expect(result.content[0].text).not.toContain('junk.js');
  });

  it('include_patterns 只发布匹配的文件', async () => {
    await fs.writeFile(path.join(tmpDir, 'a.py'), 'a');
    await fs.writeFile(path.join(tmpDir, 'b.txt'), 'b');
    mockCreateEntry();

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler(
      { summary: 'Py', paths: [tmpDir], include_patterns: ['*.py'] }, ctx
    );

    expect(result.content[0].text).toContain('已发布 1 个文件');
  });

  it('拒绝绝对路径之外的相对路径', async () => {
    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'Rel', paths: ['relative/path.py'] }, ctx);

    expect(result.isError).toBe(true);
    expect(result.content[0].text).toContain('路径必须是绝对路径');
  });

  it('安全失败：黑名单路径拒绝整个请求', async () => {
    // 构造一个 .pem 文件在允许目录内，但命中黑名单
    const keyFile = path.join(tmpDir, 'private.pem');
    await fs.writeFile(keyFile, 'SECRET KEY');

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'Key', paths: [keyFile] }, ctx);

    expect(result.content[0].text).toContain('发布被拒绝');
    expect(result.content[0].text).toContain('敏感文件保护规则');
  });

  it('安全失败：超出 allowed_paths 拒绝整个请求', async () => {
    const otherDir = await fs.mkdtemp(path.join(os.tmpdir(), 'pv-other-'));
    try {
      const file = path.join(otherDir, 'x.py');
      await fs.writeFile(file, 'x');
      // allowed 只含 tmpDir，不含 otherDir
      const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
      const result = await tool.handler({ summary: 'X', paths: [file] }, ctx);
      expect(result.content[0].text).toContain('发布被拒绝');
    } finally {
      await fs.rm(otherDir, { recursive: true, force: true });
    }
  });

  it('不存在的显式路径诚实失败并返回 isError=true', async () => {
    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler(
      { summary: 'Missing', paths: [path.join(tmpDir, 'nope.py')] }, ctx
    );
    expect(result.isError).toBe(true);
    expect(result.content[0].text).toContain('文件或目录不存在');
  });

  it('二进制文件用 base64 上传', async () => {
    await fs.writeFile(path.join(tmpDir, 'data.bin'), Buffer.from([0, 1, 2, 0, 3]));
    await fs.writeFile(path.join(tmpDir, 'ok.txt'), 'text');
    let capturedBody: { files: Array<{ filename: string; content?: string; content_base64?: string }> } | null = null;
    mockServer.use(
      http.post('http://localhost:8080/api/v1/entries', async ({ request }) => {
        capturedBody = (await request.json()) as typeof capturedBody;
        return HttpResponse.json({
          id: 1, slug: 'bin-test', summary: 'Bin', tags: [],
          files: [
            { id: 1, filename: 'ok.txt', path: null, language: 'text', size: 4 },
            { id: 2, filename: 'data.bin', path: null, language: null, size: 5 },
          ],
          created_at: '2026-01-01T00:00:00Z', expires_at: null, is_public: false,
        });
      })
    );

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'Bin', paths: [tmpDir] }, ctx);

    expect(result.content[0].text).toContain('已发布 2 个文件');
    expect(capturedBody).not.toBeNull();
    const textFile = capturedBody!.files.find(f => f.filename === 'ok.txt');
    const binFile = capturedBody!.files.find(f => f.filename === 'data.bin');
    expect(textFile?.content).toBe('text');
    expect(textFile?.content_base64).toBeUndefined();
    expect(binFile?.content).toBeUndefined();
    expect(binFile?.content_base64).toBeDefined();
    const decoded = Buffer.from(binFile!.content_base64!, 'base64');
    expect(decoded).toEqual(Buffer.from([0, 1, 2, 0, 3]));
  });

  it('超大二进制文件跳过（too_large）', async () => {
    const bigFile = path.join(tmpDir, 'big.bin');
    const bigBuf = Buffer.alloc(21 * 1024 * 1024, 0);
    await fs.writeFile(bigFile, bigBuf);
    await fs.writeFile(path.join(tmpDir, 'small.txt'), 'ok');
    mockCreateEntry();

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'Big', paths: [tmpDir] }, ctx);

    expect(result.content[0].text).toContain('已发布 1 个文件');
    expect(result.content[0].text).toContain('超过 20MB');
  });

  it('混合文本+二进制：文本走 content，二进制走 content_base64', async () => {
    await fs.writeFile(path.join(tmpDir, 'code.py'), 'print("hi")');
    const pngBuf = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47]), Buffer.alloc(100, 0)]);
    await fs.writeFile(path.join(tmpDir, 'img.png'), pngBuf);
    let capturedBody: { files: Array<{ filename: string; content?: string; content_base64?: string }> } | null = null;
    mockServer.use(
      http.post('http://localhost:8080/api/v1/entries', async ({ request }) => {
        capturedBody = (await request.json()) as typeof capturedBody;
        return HttpResponse.json({
          id: 1, slug: 'mix-test', summary: 'Mix', tags: [],
          files: [
            { id: 1, filename: 'code.py', path: null, language: 'python', size: 12 },
            { id: 2, filename: 'img.png', path: null, language: null, size: 104 },
          ],
          created_at: '2026-01-01T00:00:00Z', expires_at: null, is_public: false,
        });
      })
    );

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'Mix', paths: [tmpDir] }, ctx);

    expect(result.content[0].text).toContain('已发布 2 个文件');
    expect(capturedBody).not.toBeNull();
    const pyFile = capturedBody!.files.find(f => f.filename === 'code.py');
    const pngFile = capturedBody!.files.find(f => f.filename === 'img.png');
    expect(pyFile?.content).toBe('print("hi")');
    expect(pyFile?.content_base64).toBeUndefined();
    expect(pngFile?.content).toBeUndefined();
    expect(pngFile?.content_base64).toBeDefined();
  });

  it('文件名/后缀从路径自动推断，不要求传 language', async () => {
    const file = path.join(tmpDir, 'doc.md');
    await fs.writeFile(file, '# title');
    let capturedBody: { files: Array<{ filename: string; language?: string }> } | null = null;
    mockServer.use(
      http.post('http://localhost:8080/api/v1/entries', async ({ request }) => {
        capturedBody = (await request.json()) as typeof capturedBody;
        return HttpResponse.json({
          id: 1, slug: 'md-test', summary: 'Doc', tags: [],
          files: [{ id: 1, filename: 'doc.md', path: null, language: 'markdown', size: 7 }],
          created_at: '2026-01-01T00:00:00Z', expires_at: null, is_public: true,
        });
      })
    );

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    await tool.handler({ summary: 'Doc', paths: [file] }, ctx);

    expect(capturedBody).not.toBeNull();
    expect(capturedBody!.files[0].filename).toBe('doc.md');
    // 不传 language，由后端 detect_language 处理
    expect(capturedBody!.files[0].language).toBeUndefined();
  });

  it('默认白名单：允许 cwd + os.tmpdir() 下文件', async () => {
    // tmpDir 在 os.tmpdir() 下，零配置应允许
    const file = path.join(tmpDir, 'x.py');
    await fs.writeFile(file, 'x');
    mockCreateEntry();

    const tool = publishFilesTool(client, makeConfig('local', []));
    const result = await tool.handler({ summary: 'X', paths: [file] }, ctx);
    expect(result.content[0].text).toContain('已发布 1 个文件');
  });

  it('默认白名单：拒绝 cwd/tmpdir 外文件', async () => {
    // The "outside" directory must live on a writable filesystem whose realpath
    // is neither inside process.cwd() nor os.tmpdir() (some environments symlink
    // /var/tmp -> /tmp, making /var/tmp inside the default allowlist).
    const defaultAllowed = await Promise.all(
      [process.cwd(), os.tmpdir()].map(async (d) => {
        try {
          return await fs.realpath(d);
        } catch {
          return path.resolve(d);
        }
      }),
    );
    const isInsideDefault = (candidate: string) =>
      defaultAllowed.some((base) => candidate === base || candidate.startsWith(base + path.sep));

    let outsideDir: string | null = null;
    for (const parent of ['/var/tmp', '/dev/shm']) {
      try {
        const realParent = await fs.realpath(parent);
        if (isInsideDefault(realParent)) continue;
        const created = await fs.mkdtemp(path.join(realParent, 'pv-outside-'));
        const realCreated = await fs.realpath(created);
        if (isInsideDefault(realCreated)) {
          await fs.rm(created, { recursive: true, force: true }).catch(() => {});
          continue;
        }
        outsideDir = created;
        break;
      } catch (error) {
        const code = (error as NodeJS.ErrnoException).code;
        if (code === 'EROFS' || code === 'EACCES' || code === 'ENOENT') {
          continue;
        }
        throw error;
      }
    }
    if (!outsideDir) {
      console.warn('[skip] no writable directory outside default cwd/tmpdir allowlist in this environment');
      return;
    }
    const file = path.join(outsideDir, 'notes.md');
    await fs.writeFile(file, '# notes');

    try {
      const tool = publishFilesTool(client, makeConfig('local', []));
      const result = await tool.handler({ summary: 'X', paths: [file] }, ctx);
      expect(result.content[0].text).toContain('发布被拒绝');
      expect(result.content[0].text).toContain('超出允许范围');
    } finally {
      await fs.rm(outsideDir, { recursive: true, force: true }).catch(() => {});
    }
  });

  it('cwd 为根目录时拒绝使用', async () => {
    const root = path.parse(process.cwd()).root;
    const cwdSpy = vi.spyOn(process, 'cwd').mockReturnValue(root);
    try {
      const file = path.join(tmpDir, 'x.py');
      await fs.writeFile(file, 'x');
      const tool = publishFilesTool(client, makeConfig('local', []));
      const result = await tool.handler({ summary: 'Root', paths: [file] }, ctx);
      expect(result.content[0].text).toContain('未配置 allowed_paths');
      expect(result.content[0].text).toContain('根目录');
    } finally {
      cwdSpy.mockRestore();
    }
  });

  it('trust_all_paths: true 允许 cwd 外普通文件', async () => {
    const otherDir = await fs.mkdtemp(path.join(os.tmpdir(), 'pv-trust-'));
    try {
      const file = path.join(otherDir, 'x.py');
      await fs.writeFile(file, 'x');
      mockCreateEntry();

      const tool = publishFilesTool(client, makeConfig('local', [], true));
      const result = await tool.handler({ summary: 'X', paths: [file] }, ctx);
      expect(result.content[0].text).toContain('已发布 1 个文件');
    } finally {
      await fs.rm(otherDir, { recursive: true, force: true });
    }
  });

  it('trust_all_paths: true 仍被 denylist 拒绝', async () => {
    const file = path.join(tmpDir, '.env');
    await fs.writeFile(file, 'SECRET=123');

    const tool = publishFilesTool(client, makeConfig('local', [], true));
    const result = await tool.handler({ summary: 'X', paths: [file] }, ctx);
    expect(result.content[0].text).toContain('发布被拒绝');
    expect(result.content[0].text).toContain('敏感文件保护规则');
  });

  it('trust_all_paths: true + allowed_paths 同时配置 → trust 优先', async () => {
    const otherDir = await fs.mkdtemp(path.join(os.tmpdir(), 'pv-trust2-'));
    try {
      const file = path.join(otherDir, 'x.py');
      await fs.writeFile(file, 'x');
      mockCreateEntry();

      // allowed_paths 不含 otherDir，但 trust_all_paths=true 生效
      const tool = publishFilesTool(client, makeConfig('local', [tmpDir], true));
      const result = await tool.handler({ summary: 'X', paths: [file] }, ctx);
      expect(result.content[0].text).toContain('已发布 1 个文件');
    } finally {
      await fs.rm(otherDir, { recursive: true, force: true });
    }
  });

  it('denylist: .env / .env.local / secrets.env 始终拒绝', async () => {
    for (const name of ['.env', '.env.local', 'secrets.env']) {
      const file = path.join(tmpDir, name);
      await fs.writeFile(file, 'SECRET=123');
      const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
      const result = await tool.handler({ summary: 'X', paths: [file] }, ctx);
      expect(result.content[0].text).toContain('发布被拒绝');
      await fs.unlink(file).catch(() => {});
    }
  });

  it('denylist: .npmrc / .pypirc / .git-credentials / .kube/config / .docker/config.json 始终拒绝', async () => {
    const files = [
      path.join(tmpDir, '.npmrc'),
      path.join(tmpDir, '.pypirc'),
      path.join(tmpDir, '.git-credentials'),
      path.join(tmpDir, '.kube', 'config'),
      path.join(tmpDir, '.docker', 'config.json'),
    ];
    for (const f of files) {
      await fs.mkdir(path.dirname(f), { recursive: true });
      await fs.writeFile(f, 'secret');
      const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
      const result = await tool.handler({ summary: 'X', paths: [f] }, ctx);
      expect(result.content[0].text).toContain('发布被拒绝');
      await fs.rm(path.dirname(f), { recursive: true, force: true }).catch(() => {});
    }
  });

  it('denylist: symlink 经 realpath 后仍拒绝', async () => {
    const target = path.join(tmpDir, 'real.pem');
    const link = path.join(tmpDir, 'link.pem');
    await fs.writeFile(target, 'SECRET');
    await fs.symlink(target, link);

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'X', paths: [link] }, ctx);
    expect(result.content[0].text).toContain('发布被拒绝');
  });

  it('is_public 未传 → 省略该字段，由服务端应用凭证默认发布策略', async () => {
    const file = path.join(tmpDir, 'pub.md');
    await fs.writeFile(file, 'text');
    let capturedBody: Record<string, unknown> | null = null;
    mockServer.use(
      http.post('http://localhost:8080/api/v1/entries', async ({ request }) => {
        capturedBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ id: 1, slug: 't', summary: 'T', tags: [], files: [], created_at: '2026-01-01T00:00:00Z', expires_at: null, is_public: false });
      })
    );

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'T', paths: [file] }, ctx);
    expect(result.isError).toBeFalsy();
    expect(capturedBody).not.toBeNull();
    expect('is_public' in (capturedBody ?? {})).toBe(false);
    expect(capturedBody?.is_public).toBeUndefined();
  });

  it('is_public: false → 显式发送私有', async () => {
    const file = path.join(tmpDir, 'priv.md');
    await fs.writeFile(file, 'secret text');
    let capturedBody: { is_public?: boolean } | null = null;
    mockServer.use(
      http.post('http://localhost:8080/api/v1/entries', async ({ request }) => {
        capturedBody = (await request.json()) as typeof capturedBody;
        return HttpResponse.json({ id: 2, slug: 'priv', summary: 'P', tags: [], files: [], created_at: '2026-01-01T00:00:00Z', expires_at: null, is_public: false });
      })
    );

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    await tool.handler({ summary: 'P', paths: [file], is_public: false }, ctx);
    expect(capturedBody?.is_public).toBe(false);
  });

  it('is_public: true → 公开', async () => {
    const file = path.join(tmpDir, 'pub.md');
    await fs.writeFile(file, 'text');
    let capturedBody: { is_public?: boolean } | null = null;
    mockServer.use(
      http.post('http://localhost:8080/api/v1/entries', async ({ request }) => {
        capturedBody = (await request.json()) as typeof capturedBody;
        return HttpResponse.json({ id: 1, slug: 't', summary: 'T', tags: [], files: [], created_at: '2026-01-01T00:00:00Z', expires_at: null, is_public: true });
      })
    );

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    await tool.handler({ summary: 'T', paths: [file], is_public: true }, ctx);
    expect(capturedBody?.is_public).toBe(true);
  });

  it('BDD-20 返回结果含 Raw URL（publicUrl 同源）', async () => {
    const file = path.join(tmpDir, 'main.py');
    await fs.writeFile(file, 'print("hello")');
    mockCreateEntry();

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'Test', paths: [file] }, ctx);

    expect(result.isError).toBeFalsy();
    expect(result.content[0].text).toContain(
      'Raw URL: http://localhost:8080/api/v1/entries/pub-test/raw'
    );
    expect(result.content[0].text).toContain('Link: http://localhost:8080/pub-test');
  });
});

// ─── T001: translatePath + expandHome (AC1-AC8) ──────────────────────────────
//
// phase: P3
// task_id: T001
// parent: P2-design.md
// trace_id: T001-P3-20260615
//
// These tests target the translatePath / expandHome functions that do NOT exist
// yet. They should all FAIL (assertion failure) until P4 implementation lands.

describe('T001: translatePath (AC1/AC4/AC5)', () => {
  const namespaces = {
    'docker-a': { '/opt/data': '/home/host/docker-data1' },
    'docker-b': { '/opt/data': '/home/host/docker-data2' },
    'docker-x': { '/opt/data': '/home/host/d1', '/opt/data/sub': '/home/host/d2' },
  };

  it('AC1: 基本路径翻译（namespace docker-a）', () => {
    const result = translatePath('/opt/data/report.md', 'docker-a', namespaces);
    expect(result).toBe('/home/host/docker-data1/report.md');
  });

  it('AC1: 精确匹配容器根路径', () => {
    const result = translatePath('/opt/data', 'docker-a', namespaces);
    expect(result).toBe('/home/host/docker-data1');
  });

  it('AC5: 最长前缀匹配 /opt/data/sub 优先于 /opt/data', () => {
    const result = translatePath('/opt/data/sub/x.md', 'docker-x', namespaces);
    expect(result).toBe('/home/host/d2/x.md');
  });

  it('AC5: 短前缀仍对非子路径生效', () => {
    const result = translatePath('/opt/data/other/y.md', 'docker-x', namespaces);
    expect(result).toBe('/home/host/d1/other/y.md');
  });

  it('AC6: 多 namespace 隔离 — docker-a 翻译到 data1', () => {
    const result = translatePath('/opt/data/x.md', 'docker-a', namespaces);
    expect(result).toBe('/home/host/docker-data1/x.md');
  });

  it('AC6: 多 namespace 隔离 — docker-b 翻译到 data2', () => {
    const result = translatePath('/opt/data/x.md', 'docker-b', namespaces);
    expect(result).toBe('/home/host/docker-data2/x.md');
  });

  it('AC4: 无 namespace → 不翻译，原样返回', () => {
    const result = translatePath('/home/user/project/file.md', undefined, namespaces);
    expect(result).toBe('/home/user/project/file.md');
  });

  it('AC4: namespace 为空字符串 → 不翻译', () => {
    const result = translatePath('/home/user/project/file.md', '', namespaces);
    expect(result).toBe('/home/user/project/file.md');
  });

  it('路径无匹配映射 → 原样返回（后续 allowlist 会拦）', () => {
    const result = translatePath('/unrelated/path', 'docker-a', namespaces);
    expect(result).toBe('/unrelated/path');
  });
});

describe('T001: translatePath + 安全链集成 (AC2/AC8)', () => {
  it('AC2: 翻译后路径不在 allowlist → 被拒绝', async () => {
    const hostDir = await fs.mkdtemp(path.join(os.tmpdir(), 'pv-ac2-host-'));
    const allowedDir = await fs.mkdtemp(path.join(os.tmpdir(), 'pv-ac2-allowed-'));
    try {
      const hostFile = path.join(hostDir, 'report.md');
      await fs.writeFile(hostFile, 'content');
      const namespaces = { 'docker-a': { '/opt/data': hostDir } };
      const ctxWithNs: SessionContext = {
        userToken: 'rc_live_test', userId: 1, username: 'alice',
        namespace: 'docker-a', pathNamespaces: namespaces,
      };
      const tool = publishFilesTool(client, makeConfig('local', [allowedDir]));
      const result = await tool.handler({ summary: 'AC2', paths: ['/opt/data/report.md'] }, ctxWithNs);
      expect(result.content[0].text).toContain('发布被拒绝');
      expect(result.content[0].text).not.toContain(hostDir);
    } finally {
      await fs.rm(hostDir, { recursive: true, force: true });
      await fs.rm(allowedDir, { recursive: true, force: true });
    }
  });

  it('AC2: 错误信息只含容器路径，不含主机路径', async () => {
    const hostDir = await fs.mkdtemp(path.join(os.tmpdir(), 'pv-ac2err-'));
    const allowedDir = await fs.mkdtemp(path.join(os.tmpdir(), 'pv-ac2err2-'));
    try {
      const hostFile = path.join(hostDir, 'secret.md');
      await fs.writeFile(hostFile, 'data');
      const namespaces = { 'docker-a': { '/opt/data': hostDir } };
      const ctxWithNs: SessionContext = {
        userToken: 'rc_live_test', userId: 1, username: 'alice',
        namespace: 'docker-a', pathNamespaces: namespaces,
      };
      const tool = publishFilesTool(client, makeConfig('local', [allowedDir]));
      const result = await tool.handler({ summary: 'AC2err', paths: ['/opt/data/secret.md'] }, ctxWithNs);
      expect(result.content[0].text).toContain('/opt/data/secret.md');
      expect(result.content[0].text).not.toContain(hostDir);
    } finally {
      await fs.rm(hostDir, { recursive: true, force: true });
      await fs.rm(allowedDir, { recursive: true, force: true });
    }
  });

  it('AC8: 翻译后路径命中 denylist → 被拒绝', async () => {
    const hostDir = await fs.mkdtemp(path.join(os.tmpdir(), 'pv-ac8-'));
    try {
      const pemFile = path.join(hostDir, 'private.pem');
      await fs.writeFile(pemFile, 'KEY DATA');
      const namespaces = { 'docker-a': { '/opt/secrets': hostDir } };
      const ctxWithNs: SessionContext = {
        userToken: 'rc_live_test', userId: 1, username: 'alice',
        namespace: 'docker-a', pathNamespaces: namespaces,
      };
      const tool = publishFilesTool(client, makeConfig('local', [hostDir]));
      const result = await tool.handler({ summary: 'AC8', paths: ['/opt/secrets/private.pem'] }, ctxWithNs);
      expect(result.content[0].text).toContain('发布被拒绝');
      expect(result.content[0].text).toContain('敏感文件保护规则');
    } finally {
      await fs.rm(hostDir, { recursive: true, force: true });
    }
  });
});

describe('T001: expandHome (AC7)', () => {
  it('AC7: ~/xxx 正确展开为 $HOME/xxx', () => {
    const home = os.homedir();
    const result = expandHome('~/projects');
    expect(result).toBe(path.join(home, 'projects'));
  });

  it('AC7: 裸 ~ 展开为 $HOME', () => {
    const home = os.homedir();
    const result = expandHome('~');
    expect(result).toBe(home);
  });

  it('非 ~ 开头路径原样返回', () => {
    const result = expandHome('/absolute/path');
    expect(result).toBe('/absolute/path');
  });

  it('相对路径原样返回', () => {
    const result = expandHome('relative/path');
    expect(result).toBe('relative/path');
  });

  it('~other 不展开（仅 ~ 和 ~/ 展开）', () => {
    const result = expandHome('~other/projects');
    expect(result).toBe('~other/projects');
  });
});


// contract: G3-C4
describe('G3-C4: primary_path forwarding in publish_files & create_entry', () => {
  let tmpDir: string;

  beforeEach(async () => {
    tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), 'pv-primary-test-'));
  });

  afterEach(async () => {
    await fs.rm(tmpDir, { recursive: true, force: true });
  });

  it('publish_files forwards primary_path to backend API when specified', async () => {
    await fs.writeFile(path.join(tmpDir, 'README.md'), '# Readme');
    await fs.writeFile(path.join(tmpDir, 'guide.md'), '# Guide');
    let capturedBody: { primary_path?: string; files?: Array<{ filename: string }> } | null = null;

    mockServer.use(
      http.post('http://localhost:8080/api/v1/entries', async ({ request }) => {
        capturedBody = (await request.json()) as typeof capturedBody;
        return HttpResponse.json({
          id: 1,
          slug: 'pub-primary',
          summary: 'Primary Publish',
          tags: [],
          files: [
            { id: 1, filename: 'README.md', path: 'README.md', language: 'markdown', size: 8, is_primary: false },
            { id: 2, filename: 'guide.md', path: 'guide.md', language: 'markdown', size: 7, is_primary: true },
          ],
          created_at: '2026-01-01T00:00:00Z',
          expires_at: null,
          is_public: true,
        });
      })
    );

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler(
      { summary: 'Primary Publish', paths: [tmpDir], primary_path: 'guide.md' },
      ctx,
    );

    expect(result.isError).toBeFalsy();
    expect(capturedBody?.primary_path).toBe('guide.md');
  });

  it('publish_files omits primary_path when not provided (preserves fallback)', async () => {
    const file = path.join(tmpDir, 'README.md');
    await fs.writeFile(file, '# Readme');
    let capturedBody: Record<string, unknown> | null = null;

    mockServer.use(
      http.post('http://localhost:8080/api/v1/entries', async ({ request }) => {
        capturedBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          id: 1,
          slug: 'pub-default',
          summary: 'Default Publish',
          tags: [],
          files: [{ id: 1, filename: 'README.md', path: 'README.md', language: 'markdown', size: 8 }],
          created_at: '2026-01-01T00:00:00Z',
          expires_at: null,
          is_public: true,
        });
      })
    );

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler({ summary: 'Default Publish', paths: [file] }, ctx);

    expect(result.isError).toBeFalsy();
    expect(capturedBody).not.toBeNull();
    expect('primary_path' in capturedBody!).toBe(false);
  });

  it('create_entry forwards primary_path to backend API when specified', async () => {
    let capturedBody: { primary_path?: string; files?: Array<{ filename: string; is_primary?: boolean }> } | null = null;

    mockServer.use(
      http.post('http://localhost:8080/api/v1/entries', async ({ request }) => {
        capturedBody = (await request.json()) as typeof capturedBody;
        return HttpResponse.json({
          id: 2,
          slug: 'create-primary',
          summary: 'Create Primary',
          tags: [],
          files: [
            { id: 1, filename: 'README.md', path: null, language: 'markdown', size: 8, is_primary: false },
            { id: 2, filename: 'spec.md', path: 'docs/spec.md', language: 'markdown', size: 6, is_primary: true },
          ],
          created_at: '2026-01-01T00:00:00Z',
          expires_at: null,
          is_public: true,
        });
      })
    );

    const tool = createEntryTool(client, 'http://localhost:8080');
    const result = await tool.handler(
      {
        summary: 'Create Primary',
        files: [
          { filename: 'README.md', content: '# Readme' },
          { filename: 'spec.md', path: 'docs/spec.md', content: '# Spec' },
        ],
        primary_path: 'docs/spec.md',
      },
      ctx,
    );

    expect(result.isError).toBeFalsy();
    expect(capturedBody?.primary_path).toBe('docs/spec.md');
  });
});


// contract: G3-C6
describe('G3-C6: publish_files MCP progress notifications', () => {
  let tmpDir: string;

  beforeEach(async () => {
    tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), 'pv-progress-test-'));
  });

  afterEach(async () => {
    await fs.rm(tmpDir, { recursive: true, force: true });
  });

  function mockMultiFileEntry() {
    mockServer.use(
      http.post('http://localhost:8080/api/v1/entries', async ({ request }) => {
        const body = (await request.json()) as { files: Array<{ filename: string; path?: string }> };
        return HttpResponse.json({
          id: 10,
          slug: 'pub-progress',
          summary: 'Progress Test',
          tags: [],
          files: body.files.map((f, i) => ({
            id: i + 1,
            filename: f.filename,
            path: f.path ?? null,
            language: 'text',
            size: 10,
          })),
          created_at: '2026-01-01T00:00:00Z',
          expires_at: null,
          is_public: true,
        });
      })
    );
  }

  it('emits increasing notifications/progress with matching progressToken across scan, read, and upload', async () => {
    await fs.mkdir(path.join(tmpDir, 'sub'));
    await fs.writeFile(path.join(tmpDir, 'a.md'), '# A');
    await fs.writeFile(path.join(tmpDir, 'b.ts'), 'export const b = 1;');
    await fs.writeFile(path.join(tmpDir, 'sub', 'c.txt'), 'hello');
    mockMultiFileEntry();

    const notifications: Array<{
      method: string;
      params: { progressToken: string | number; progress: number; total?: number; message?: string };
    }> = [];
    const sendNotification = vi.fn(async (notification) => {
      notifications.push(notification);
    });

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler(
      { summary: 'Multi-file progress', paths: [tmpDir] },
      ctx,
      { _meta: { progressToken: 'tok-multi-1' }, sendNotification },
    );

    expect(result.isError).toBeFalsy();
    expect(result.content[0].text).toContain('已发布 3 个文件');

    // Expect scan start + scan complete + 3 file reads + upload complete = 6 notifications
    expect(notifications.length).toBe(6);
    for (const n of notifications) {
      expect(n.method).toBe('notifications/progress');
      expect(n.params.progressToken).toBe('tok-multi-1');
      expect(typeof n.params.total).toBe('number');
      expect(typeof n.params.message).toBe('string');
      expect(n.params.message!.length).toBeGreaterThan(0);
    }

    // Progress must strictly increase and end at progress === total
    for (let i = 1; i < notifications.length; i++) {
      expect(notifications[i].params.progress).toBeGreaterThan(notifications[i - 1].params.progress);
    }
    const last = notifications[notifications.length - 1];
    expect(last.params.progress).toBe(last.params.total);
    expect(last.params.total).toBe(5);
  });

  it('supports numeric progressToken including 0', async () => {
    const file = path.join(tmpDir, 'zero.txt');
    await fs.writeFile(file, 'zero token');
    mockMultiFileEntry();

    const sendNotification = vi.fn(async () => {});
    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler(
      { summary: 'Numeric token 0', paths: [file] },
      ctx,
      { _meta: { progressToken: 0 }, sendNotification },
    );

    expect(result.isError).toBeFalsy();
    expect(sendNotification).toHaveBeenCalled();
    for (const [notification] of sendNotification.mock.calls) {
      expect(notification.params.progressToken).toBe(0);
    }
  });

  it('succeeds cleanly with zero notifications when progressToken is omitted', async () => {
    await fs.writeFile(path.join(tmpDir, 'one.txt'), '1');
    await fs.writeFile(path.join(tmpDir, 'two.txt'), '2');
    mockMultiFileEntry();

    const sendNotification = vi.fn(async () => {});
    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));

    // Case 1: extra omitted completely
    const res1 = await tool.handler({ summary: 'No extra', paths: [tmpDir] }, ctx);
    expect(res1.isError).toBeFalsy();
    expect(res1.content[0].text).toContain('已发布 2 个文件');

    // Case 2: sendNotification provided but _meta.progressToken omitted
    const res2 = await tool.handler(
      { summary: 'No token', paths: [tmpDir] },
      ctx,
      { _meta: {}, sendNotification },
    );
    expect(res2.isError).toBeFalsy();
    expect(sendNotification).not.toHaveBeenCalled();
  });

  it('degrades gracefully when sendNotification throws', async () => {
    const file = path.join(tmpDir, 'resilient.txt');
    await fs.writeFile(file, 'still publishes');
    mockMultiFileEntry();

    const sendNotification = vi.fn(async () => {
      throw new Error('transport closed');
    });

    const tool = publishFilesTool(client, makeConfig('local', [tmpDir]));
    const result = await tool.handler(
      { summary: 'Throwing notifier', paths: [file] },
      ctx,
      { _meta: { progressToken: 'tok-err' }, sendNotification },
    );

    expect(result.isError).toBeFalsy();
    expect(result.content[0].text).toContain('已发布 1 个文件');
    expect(sendNotification).toHaveBeenCalled();
  });

  // contract: G3-C6
  it('forwards _meta.progressToken and sendNotification end-to-end through createMCPServer tools/call handler', async () => {
    await fs.writeFile(path.join(tmpDir, 'one.md'), '# One');
    await fs.writeFile(path.join(tmpDir, 'two.ts'), 'export const two = 2;');
    mockMultiFileEntry();

    const tools = createTools(client, makeConfig('local', [tmpDir]));
    const server = createMCPServer(tools, client);

    type CallToolHandler = (
      request: {
        method: 'tools/call';
        params: {
          name: string;
          arguments?: Record<string, unknown>;
          _meta?: { progressToken?: string | number };
        };
      },
      extra: {
        signal: AbortSignal;
        requestId: number;
        _meta?: { progressToken?: string | number };
        sendNotification: (notification: {
          method: string;
          params: { progressToken: string | number; progress: number; total?: number; message?: string };
        }) => Promise<void>;
      },
    ) => Promise<{ content: Array<{ type: string; text?: string }>; isError?: boolean }>;

    const handlers = (server as unknown as { _requestHandlers: Map<string, CallToolHandler> })._requestHandlers;
    const callToolHandler = handlers.get('tools/call');
    expect(callToolHandler).toBeDefined();

    const notifications: Array<{
      method: string;
      params: { progressToken: string | number; progress: number; total?: number; message?: string };
    }> = [];
    const sendNotification = vi.fn(async (notification) => {
      notifications.push(notification);
    });

    const result = await sessionContext.run(ctx, () =>
      callToolHandler!(
        {
          method: 'tools/call',
          params: {
            name: 'publish_files',
            arguments: { summary: 'Server E2E Progress', paths: [tmpDir] },
            _meta: { progressToken: 'tok-server-e2e' },
          },
        },
        {
          signal: new AbortController().signal,
          requestId: 1,
          sendNotification,
        },
      ),
    );

    expect(result.isError).toBeFalsy();
    expect(result.content[0].text).toContain('已发布 2 个文件');
    expect(sendNotification).toHaveBeenCalled();
    expect(notifications.length).toBe(5);
    for (const n of notifications) {
      expect(n.method).toBe('notifications/progress');
      expect(n.params.progressToken).toBe('tok-server-e2e');
    }
    for (let i = 1; i < notifications.length; i++) {
      expect(notifications[i].params.progress).toBeGreaterThan(notifications[i - 1].params.progress);
    }
    const last = notifications[notifications.length - 1];
    expect(last.params.progress).toBe(last.params.total);
    expect(last.params.total).toBe(4);
  });
});
