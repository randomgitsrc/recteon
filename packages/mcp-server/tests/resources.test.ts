/**
 * T015 — MCP `resources/list` + `resources/read`.
 *
 * BDD contract:
 * - BDD-1  `resources/list` advertises one `recteon://entry/{slug}` resource per
 *          visible entry, with name/summary/mimeType and no file contents.
 * - BDD-2  `resources/read` on `recteon://entry/{slug}` returns the entry's
 *          markdown as a text resource (uri/mimeType/text), not a tool payload.
 * - BDD-3  `resources/read` on a non-markdown entry falls back to a JSON
 *          structured resource carrying every file.
 * - BDD-4  `resources/read` for an unknown/private slug → JSON-RPC error, never
 *          an empty success.
 * - BDD-5  A malformed URI → JSON-RPC InvalidParams error.
 * - BDD-6  Both requests require authentication (401 without a token).
 */
import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import request from 'supertest';
import { createExpressApp } from '../src/server.js';
import { RecteonClient } from '../src/client.js';
import { createTools } from '../src/tools/index.js';
import type { ServerConfig } from '../src/config.js';

const VALID_TOKEN = 'rc_live_resources_key';
const AUTH = `Bearer ${VALID_TOKEN}`;

const config: ServerConfig = {
  recteonUrl: 'http://localhost:8080',
  publicUrl: 'http://localhost:8080',
  port: 33333,
  host: '0.0.0.0',
  corsOrigins: ['*'],
  logLevel: 'info',
  mode: 'remote',
  allowedPaths: [],
  trustAllPaths: false,
  pathNamespaces: {},
};

interface RawFile {
  id: number;
  filename: string;
  path: string | null;
  language: string;
  is_binary: boolean;
  size: number;
  content: string | null;
  content_encoding: string | null;
  file_url: string | null;
}

function textFile(filename: string, content: string, language = 'markdown'): RawFile {
  return {
    id: 1,
    filename,
    path: null,
    language,
    is_binary: false,
    size: content.length,
    content,
    content_encoding: 'utf-8',
    file_url: null,
  };
}

function rawEntry(slug: string, files: RawFile[]) {
  return {
    slug,
    summary: `summary of ${slug}`,
    tags: ['demo'],
    created_at: '2026-01-01T00:00:00Z',
    files,
    raw_url: `http://localhost:8080/api/v1/entries/${slug}/raw`,
  };
}

function makeClient(rawBySlug: Record<string, ReturnType<typeof rawEntry>>) {
  const client = new RecteonClient({ recteonUrl: 'http://localhost:8080' });
  client.validateToken = async (token: string) =>
    token === VALID_TOKEN ? { id: 1, username: 'alice' } : null;
  client.ping = async () => true;
  client.listEntries = async () => ({
    items: Object.keys(rawBySlug).map((slug) => ({
      id: 1,
      slug,
      summary: `summary of ${slug}`,
      tags: ['demo'],
      files: [],
      created_at: '2026-01-01T00:00:00Z',
      expires_at: null,
      is_public: true,
    })),
    total: Object.keys(rawBySlug).length,
    page: 1,
    per_page: 100,
  });
  client.fetchEntryRawAuthenticated = async (slug: string) => {
    const raw = rawBySlug[slug];
    if (!raw) {
      const { RecteonApiError } = await import('../src/types.js');
      throw new RecteonApiError(404, 'Not Found');
    }
    return raw;
  };
  return client;
}

function makeApp(rawBySlug: Record<string, ReturnType<typeof rawEntry>>) {
  const client = makeClient(rawBySlug);
  return createExpressApp(createTools(client, config), config, client);
}

const rpc = (method: string, params: unknown = {}, id = 7) => ({
  jsonrpc: '2.0',
  id,
  method,
  params,
});

describe('MCP resources (T015)', () => {
  let app: ReturnType<typeof makeApp>;

  beforeEach(() => {
    app = makeApp({
      'doc-entry': rawEntry('doc-entry', [textFile('README.md', '# Hello\n\nbody\n')]),
      'code-entry': rawEntry('code-entry', [textFile('main.py', "print('hi')\n", 'python')]),
    });
  });

  afterEach(() => {
    /* nothing to reset: each test builds a fresh app */
  });

  it('BDD-1: resources/list advertises one resource per entry', async () => {
    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', AUTH)
      .send(rpc('resources/list'));

    expect(res.status).toBe(200);
    const resources = res.body.result.resources as Array<Record<string, unknown>>;
    expect(resources).toHaveLength(2);
    const uris = resources.map((r) => r.uri).sort();
    expect(uris).toEqual(['recteon://entry/code-entry', 'recteon://entry/doc-entry']);
    const doc = resources.find((r) => r.uri === 'recteon://entry/doc-entry')!;
    expect(doc.name).toContain('doc-entry');
    expect(doc.mimeType).toBe('text/markdown');
    expect(doc.size).toBeUndefined();
    expect(JSON.stringify(doc)).not.toContain('# Hello');
  });

  it('BDD-2: resources/read returns the markdown as a text resource', async () => {
    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', AUTH)
      .send(rpc('resources/read', { uri: 'recteon://entry/doc-entry' }));

    expect(res.status).toBe(200);
    const contents = res.body.result.contents as Array<Record<string, unknown>>;
    expect(contents).toHaveLength(1);
    expect(contents[0].uri).toBe('recteon://entry/doc-entry');
    expect(contents[0].mimeType).toBe('text/markdown');
    expect(contents[0].text).toContain('# Hello');
  });

  it('BDD-3: resources/read falls back to structured JSON when no markdown exists', async () => {
    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', AUTH)
      .send(rpc('resources/read', { uri: 'recteon://entry/code-entry' }));

    expect(res.status).toBe(200);
    const contents = res.body.result.contents as Array<Record<string, unknown>>;
    expect(contents).toHaveLength(1);
    expect(contents[0].mimeType).toBe('application/json');
    const payload = JSON.parse(contents[0].text as string);
    expect(payload.slug).toBe('code-entry');
    expect(payload.files[0].filename).toBe('main.py');
  });

  it('BDD-4: resources/read on an unknown entry returns a JSON-RPC error', async () => {
    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', AUTH)
      .send(rpc('resources/read', { uri: 'recteon://entry/missing-entry' }));

    expect(res.status).toBe(200);
    expect(res.body.result).toBeUndefined();
    expect(res.body.error).toBeDefined();
    expect(String(res.body.error.message)).toMatch(/missing-entry/);
  });

  it('BDD-5: a malformed resource URI is rejected as invalid params', async () => {
    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', AUTH)
      .send(rpc('resources/read', { uri: 'https://example.com/not-a-recteon-uri' }));

    expect(res.status).toBe(200);
    expect(res.body.error).toBeDefined();
    expect(res.body.error.code).toBe(-32602);
  });

  it('BDD-6: both resource methods require authentication', async () => {
    for (const method of ['resources/list', 'resources/read']) {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .send(rpc(method, { uri: 'recteon://entry/doc-entry' }));
      expect(res.status).toBe(401);
    }
  });
});
