// contract: G12-C3
// contract: G12-C4
import http from 'node:http';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createExpressApp } from '../src/server.js';
import { createEntryTool } from '../src/tools/createEntry.js';
import { mergeConfig } from '../src/config/merge.js';
import type { RecteonClient } from '../src/client.js';
import type { ServerConfig, ToolDefinition } from '../src/types.js';

function makeConfig(overrides: Partial<ServerConfig> = {}): ServerConfig {
  return {
    recteonUrl: 'http://127.0.0.1:18080',
    publicUrl: 'https://hub.recteon.com',
    port: 0,
    host: '127.0.0.1',
    corsOrigins: ['https://allowed.example'],
    jsonBodyLimit: '200kb',
    logLevel: 'silent',
    mode: 'remote',
    allowedPaths: [],
    trustAllPaths: false,
    pathNamespaces: {},
    configSource: 'env',
    configPath: null,
    oauthEnabled: false,
    ...overrides,
  };
}

function makeMockClient(): RecteonClient {
  return {
    getBaseUrl: () => 'http://127.0.0.1:18080',
    validateToken: vi.fn().mockImplementation(async (token: string) => {
      if (token === 'rc_live_valid') {
        return { id: 7, username: 'alice' };
      }
      return null;
    }),
    createEntry: vi.fn().mockResolvedValue({
      id: 42,
      slug: 'honest-slug',
      summary: 'Honest Entry',
      is_public: true,
      files: [{ id: 1, filename: 'index.html', path: null, language: 'html', size: 12 }],
      created_at: '2026-12-29T00:00:00Z',
      expires_at: null,
    }),
    ping: vi.fn().mockResolvedValue(true),
  } as unknown as RecteonClient;
}

describe('G12-C3: MCP auth-before-JSON body limit and structured JSON errors', () => {
  const servers: http.Server[] = [];

  afterEach(async () => {
    while (servers.length > 0) {
      const s = servers.pop()!;
      await new Promise<void>((resolve) => s.close(() => resolve()));
    }
  });

  async function startServer(config: ServerConfig, tools: ToolDefinition[], client: RecteonClient) {
    const app = createExpressApp(tools, config, client);
    const server = http.createServer(app);
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', () => resolve()));
    servers.push(server);
    const addr = server.address();
    if (!addr || typeof addr === 'string') {
      throw new Error('Failed to bind ephemeral server port');
    }
    return `http://127.0.0.1:${addr.port}`;
  }

  it('mergeConfig reads MCP_JSON_BODY_LIMIT and defaults to 10mb', () => {
    const defaultCfg = mergeConfig(null, {
      RECTEON_URL: 'http://127.0.0.1:8080',
      RECTEON_PUBLIC_URL: 'https://hub.recteon.com',
    });
    expect(defaultCfg.jsonBodyLimit).toBe('10mb');

    const envCfg = mergeConfig(null, {
      RECTEON_URL: 'http://127.0.0.1:8080',
      RECTEON_PUBLIC_URL: 'https://hub.recteon.com',
      MCP_JSON_BODY_LIMIT: '4mb',
    });
    expect(envCfg.jsonBodyLimit).toBe('4mb');
  });

  it('returns 401 (NOT 413) for unauthenticated oversized payloads >200KB', async () => {
    const client = makeMockClient();
    const baseUrl = await startServer(makeConfig({ jsonBodyLimit: '150kb' }), [], client);
    const hugeBody = JSON.stringify({
      jsonrpc: '2.0',
      id: 1,
      method: 'tools/list',
      params: { pad: 'x'.repeat(250 * 1024) },
    });

    const res = await fetch(`${baseUrl}/mcp`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: hugeBody,
    });
    expect(res.status).toBe(401);
    const text = await res.text();
    expect(text).not.toContain('node_modules');
    expect(text).not.toContain('<html');
    const json = JSON.parse(text);
    expect(json.error).toBeTruthy();
  });

  it('returns 403 (NOT 413) for invalid Origin oversized payloads', async () => {
    const client = makeMockClient();
    const baseUrl = await startServer(makeConfig({ jsonBodyLimit: '150kb' }), [], client);
    const hugeBody = JSON.stringify({
      jsonrpc: '2.0',
      id: 1,
      method: 'tools/list',
      params: { pad: 'y'.repeat(250 * 1024) },
    });

    const res = await fetch(`${baseUrl}/mcp`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Origin: 'https://evil.example',
        Authorization: 'Bearer rc_live_valid',
      },
      body: hugeBody,
    });
    expect(res.status).toBe(403);
    const json = await res.json();
    expect(json.error).toContain('Origin');
  });

  it('accepts authenticated 115KB+ JSON payloads (exceeding Express old 100KB default)', async () => {
    const client = makeMockClient();
    const tool = createEntryTool(client, 'https://hub.recteon.com');
    const baseUrl = await startServer(makeConfig({ jsonBodyLimit: '2mb' }), [tool], client);

    const largeContent = 'A'.repeat(120 * 1024);
    const rpcBody = JSON.stringify({
      jsonrpc: '2.0',
      id: 1,
      method: 'tools/call',
      params: {
        name: 'create_entry',
        arguments: {
          summary: '120KB payload test',
          files: [{ filename: 'large.txt', content: largeContent }],
        },
      },
    });
    expect(Buffer.byteLength(rpcBody, 'utf8')).toBeGreaterThan(115 * 1024);

    const res = await fetch(`${baseUrl}/mcp`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json, text/event-stream',
        Authorization: 'Bearer rc_live_valid',
      },
      body: rpcBody,
    });
    expect(res.status).toBe(200);
    const json = await res.json();
    expect(json.result?.content?.[0]?.text).toContain('https://hub.recteon.com/honest-slug');
  });

  it('returns structured JSON 413 with PAYLOAD_TOO_LARGE and no stack trace when authenticated body exceeds limit', async () => {
    const client = makeMockClient();
    const baseUrl = await startServer(makeConfig({ jsonBodyLimit: '150kb' }), [], client);
    const tooLargeBody = JSON.stringify({
      jsonrpc: '2.0',
      id: 2,
      method: 'tools/list',
      params: { pad: 'z'.repeat(220 * 1024) },
    });

    const res = await fetch(`${baseUrl}/mcp`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: 'Bearer rc_live_valid',
      },
      body: tooLargeBody,
    });
    expect(res.status).toBe(413);
    expect(res.headers.get('content-type')).toContain('application/json');
    const raw = await res.text();
    expect(raw).not.toContain('node_modules');
    expect(raw).not.toContain('<!DOCTYPE');
    const json = JSON.parse(raw);
    expect(json.error?.code).toBe('PAYLOAD_TOO_LARGE');
    expect(json.error?.details?.limit).toBe('150kb');
  });

  it('returns structured JSON 400 for malformed JSON after auth succeeds', async () => {
    const client = makeMockClient();
    const baseUrl = await startServer(makeConfig({ jsonBodyLimit: '150kb' }), [], client);

    const res = await fetch(`${baseUrl}/mcp`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: 'Bearer rc_live_valid',
      },
      body: '{invalid-json',
    });
    expect(res.status).toBe(400);
    expect(res.headers.get('content-type')).toContain('application/json');
    const json = await res.json();
    expect(json.error?.code).toBe('INVALID_JSON');
  });
});

describe('G12-C4: Honest delivery contract in create_entry', () => {
  it('documents UTF-8-only limitation, forbids fake placeholder/SVG substitutes, and includes Add Files URL', async () => {
    const client = makeMockClient();
    const tool = createEntryTool(client, 'https://hub.recteon.com');

    expect(tool.description).toMatch(/UTF-8 text files ONLY/i);
    expect(tool.description).toMatch(/STRICTLY FORBIDDEN/i);
    expect(tool.description).toMatch(/SVG/i);
    expect(tool.description).toContain('https://hub.recteon.com/<slug>?action=upload');

    const result = await tool.handler(
      {
        summary: 'Honest Entry',
        files: [{ filename: 'index.html', content: '<p>hi</p>' }],
      },
      { userToken: 'rc_live_valid', userId: 7, username: 'alice' },
    );

    const text = result.content[0].text ?? '';
    expect(text).toContain('Add Files URL: https://hub.recteon.com/honest-slug?action=upload');
  });

  it('registers G16 versioned update_entry alongside create_entry in createTools', async () => {
    const { createTools } = await import('../src/tools/index.js');
    const client = makeMockClient();
    const tools = createTools(client, makeConfig());
    const names = tools.map((t) => t.name);
    expect(names).toContain('create_entry');
    expect(names).toContain('update_entry');
    const updateTool = tools.find((t) => t.name === 'update_entry')!;
    const props = (updateTool.inputSchema as { properties?: Record<string, unknown> }).properties ?? {};
    expect(props).toHaveProperty('base_version');
  });
});
