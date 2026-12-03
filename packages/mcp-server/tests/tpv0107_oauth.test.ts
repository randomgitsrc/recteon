// ─── TPV0107 unified-auth-mcp-authorization: MCP Server 域 TDD 测试（BDD-33–37，红灯）───
//
// phase: P3
// task_id: TPV0107
// parent: P2-design.md (Q5/Q6/Q7/Q12, §1.1 M1/M5, b11-mcp)
// trace_id: TPV0107-P3-test-designer-mcp-20261129
//
// 说明：本文件为 P3 纯红灯测试，未修改任何 src/ 生产代码或既有测试。
// 使用 existsSync + 动态 import 加载待建模块，确保 Vitest 正常收集并产生 B 类 AssertionError 红灯。

import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'fs';
import { dirname, join } from 'path';
import { tmpdir } from 'os';
import { fileURLToPath } from 'url';
import { describe, it, expect, beforeAll, afterAll, afterEach } from 'vitest';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import request from 'supertest';
import { createExpressApp } from '../src/server.js';
import { RecteonClient } from '../src/client.js';
import { createTools } from '../src/tools/index.js';
import { mergeConfig } from '../src/config/merge.js';
import type { ServerConfig } from '../src/config.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const SRC_DIR = join(__dirname, '..', 'src');

const BASE_URL = 'http://localhost:8080';
const CLIENT_OAUTH_TOKEN = 'at_client_incoming_token';
const FORGED_OAUTH_TOKEN = 'at_forged_never_issued';
const DOWNSTREAM_API_TOKEN = 'at_downstream_api_token';
const LEGACY_API_KEY = 'rc_live_legacy_valid_key';
const MCP_INTROSPECTION_API_KEY = 'rc_live_mcp_introspector_key';

const mockServer = setupServer();

beforeAll(() => mockServer.listen());
afterEach(() => mockServer.resetHandlers());
afterAll(() => mockServer.close());

async function loadOptionalModule<T = Record<string, unknown>>(relJsPath: string): Promise<T> {
  const relTsPath = relJsPath.replace(/\.js$/, '.ts');
  const fullPath = join(SRC_DIR, relTsPath);
  expect(existsSync(fullPath), `待建模块缺失: packages/mcp-server/src/${relTsPath}`).toBe(true);
  return (await import(`../src/${relJsPath}`)) as T;
}

function makeServerConfig(overrides: Record<string, unknown> = {}): ServerConfig {
  return {
    recteonUrl: BASE_URL,
    publicUrl: BASE_URL,
    port: 33333,
    host: '0.0.0.0',
    corsOrigins: ['*'],
    logLevel: 'info',
    mode: 'remote',
    allowedPaths: [],
    trustAllPaths: false,
    pathNamespaces: {},
    configSource: 'default',
    configPath: null,
    ...overrides,
  } as ServerConfig;
}

function makeOAuthClient(overrides: Record<string, unknown> = {}): RecteonClient {
  return new RecteonClient({
    recteonUrl: BASE_URL,
    oauthEnabled: true,
    oauthClientId: 'mcp',
    oauthRefreshToken: 'rt_mcp_downstream_refresh',
    apiKey: MCP_INTROSPECTION_API_KEY,
    // Isolate persisted token state per client instance: several tests share one
    // isolated HOME, so a module-level default path would leak rotated tokens.
    oauthStatePath: join(
      makeStateDir(),
      `oauth-state-${Math.random().toString(36).slice(2)}.json`,
    ),
    ...overrides,
  } as ConstructorParameters<typeof RecteonClient>[0] & Record<string, unknown>);
}

function makeStateDir(): string {
  const dir = join(process.env.RECTEON_MCP_TEST_HOME || tmpdir(), 'oauth-state');
  mkdirSync(dir, { recursive: true });
  return dir;
}

/**
 * Model the real backend's `/api/v1/auth/me`: every `at_` token the AS actually
 * issued (the inbound client token and the exchanged downstream token) resolves
 * to its owning user; anything else is 401.
 */
function setupDownstreamOAuthMocks(options?: {
  onAuthMe?: (authHeader: string | null) => void;
  onTokenExchange?: (bodyText: string) => void;
  onIntrospect?: (bodyText: string, callerAuth: string | null) => void;
  inboundUserId?: number;
  downstreamUserId?: number;
  inboundVerified?: boolean;
}) {
  const inboundUserId = options?.inboundUserId ?? 1;
  const downstreamUserId = options?.downstreamUserId ?? 1;
  mockServer.use(
    // First-party token introspection: the token under inspection arrives in the
    // request BODY; the caller authenticates with its own downstream credential.
    // This is the only path by which MCP may learn about a client-provided token.
    http.post(`${BASE_URL}/api/v1/auth/oauth/introspect`, async ({ request: req }) => {
      const text = await req.text();
      const callerAuth = req.headers.get('Authorization');
      options?.onIntrospect?.(text, callerAuth);

      // Faithful to the real endpoint: it is FIRST-PARTY ONLY. An OAuth access
      // token is rejected as a caller (403) by the permission model, so a mock
      // that accepted one would hide the exact bug this test suite exists for.
      const callerIsFirstParty =
        callerAuth === `Bearer ${MCP_INTROSPECTION_API_KEY}` ||
        callerAuth === `Bearer ${LEGACY_API_KEY}`;
      if (!callerIsFirstParty) {
        return HttpResponse.json(
          { error: { code: 'FORBIDDEN', message: 'Credential scope does not permit this operation' } },
          { status: 403 },
        );
      }

      const body = JSON.parse(text) as { token?: unknown };
      if (options?.inboundVerified === false || typeof body.token !== 'string') {
        return HttpResponse.json({ active: false, user_id: null, username: null, scopes: [] });
      }
      return HttpResponse.json({
        active: true,
        user_id: inboundUserId,
        username: inboundUserId === 1 ? 'alice' : 'bob',
        scopes: ['read', 'write'],
      });
    }),
    http.get(`${BASE_URL}/.well-known/oauth-authorization-server`, () => {
      return HttpResponse.json({
        issuer: BASE_URL,
        authorization_endpoint: `${BASE_URL}/oauth/authorize`,
        token_endpoint: `${BASE_URL}/oauth/token`,
        revocation_endpoint: `${BASE_URL}/oauth/revoke`,
        response_types_supported: ['code'],
        grant_types_supported: ['authorization_code', 'refresh_token'],
        code_challenge_methods_supported: ['S256'],
      });
    }),
    http.post(`${BASE_URL}/oauth/token`, async ({ request: req }) => {
      const text = await req.text();
      options?.onTokenExchange?.(text);
      return HttpResponse.json({
        access_token: DOWNSTREAM_API_TOKEN,
        token_type: 'Bearer',
        expires_in: 3600,
        refresh_token: 'rt_mcp_downstream_rotated',
        scope: 'read write',
      });
    }),
    http.get(`${BASE_URL}/api/v1/auth/me`, ({ request: req }) => {
      const auth = req.headers.get('Authorization');
      options?.onAuthMe?.(auth);
      const isDownstream = auth === `Bearer ${DOWNSTREAM_API_TOKEN}`;
      if (isDownstream) {
        return HttpResponse.json({
          id: downstreamUserId,
          username: downstreamUserId === 1 ? 'alice' : 'bob',
          display_name: downstreamUserId === 1 ? 'Alice' : 'Bob',
          is_active: true,
          is_admin: false,
          created_at: '2026-01-01T00:00:00Z',
        });
      }
      // The inbound client token must NEVER be presented to /auth/me (no pass-through).
      if (auth === `Bearer ${LEGACY_API_KEY}`) {
        return HttpResponse.json({
          id: 1,
          username: 'alice',
          display_name: 'Alice',
          is_active: true,
          is_admin: false,
          created_at: '2026-01-01T00:00:00Z',
        });
      }
      return HttpResponse.json(
        { error: { code: 'UNAUTHORIZED', message: 'Invalid or passthrough token' } },
        { status: 401 },
      );
    }),
  );
}

const INIT_REQUEST = {
  jsonrpc: '2.0',
  id: 1,
  method: 'initialize',
  params: {
    protocolVersion: '2025-03-26',
    capabilities: {},
    clientInfo: { name: 'tpv0107-test', version: '1.0' },
  },
};

// ─── BDD-33: MCP 侧与后端使用同一套凭证判别口径 ──────────────────────────────
describe('BDD-33: MCP 与后端凭证判别一致性', () => {
  it('BDD-33-1: src/credential.ts 导出同源 CREDENTIAL_PREFIXES 并无歧义判别 rc_live_ / at_ / JWT / 非法格式', async () => {
    const mod = await loadOptionalModule<{
      CREDENTIAL_PREFIXES?: Record<string, string>;
      classifyAuthorizationHeader?: (header: string | undefined) => { kind: string; token: string } | null;
    }>('credential.js');

    expect(mod.CREDENTIAL_PREFIXES).toBeDefined();
    expect(mod.CREDENTIAL_PREFIXES?.API_KEY).toBe('rc_live_');
    expect(mod.CREDENTIAL_PREFIXES?.OAUTH_ACCESS_TOKEN).toBe('at_');
    expect(typeof mod.classifyAuthorizationHeader).toBe('function');

    const classify = mod.classifyAuthorizationHeader!;
    expect(classify('Bearer rc_live_valid_key_123')).toMatchObject({
      kind: 'API_KEY',
      token: 'rc_live_valid_key_123',
    });
    expect(classify('Bearer at_oauth_token_123')).toMatchObject({
      kind: 'OAUTH_ACCESS_TOKEN',
      token: 'at_oauth_token_123',
    });
    expect(classify('Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig_part')).toMatchObject({
      kind: 'SESSION_JWT',
    });

    // 非法格式/缺失前缀：统一返回 null，不抛异常、不降级为可用凭证
    expect(classify(undefined)).toBeNull();
    expect(classify('')).toBeNull();
    expect(classify('Bearer ')).toBeNull();
    expect(classify('Bearer random_garbage_string')).toBeNull();
    expect(classify('Basic dXNlcjpwYXNz')).toBeNull();
    expect(classify('Bearer a.b.c.d')).toBeNull();
    expect(classify('Bearer bad$chars.part.sig')).toBeNull();
  });

  it('BDD-33-2: POST /mcp 识别并接受 OAuth bearer token (at_ 前缀) 完成 initialize', async () => {
    setupDownstreamOAuthMocks();
    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send(INIT_REQUEST);

    expect(res.status).toBe(200);
    expect(res.body.jsonrpc).toBe('2.0');
    expect(res.body.result).toBeDefined();
  });

  it('BDD-33-3: POST /mcp 对伪造 at_ token、SESSION_JWT 与非法格式均返回 401 且不静默降级', async () => {
    mockServer.use(
      http.post(`${BASE_URL}/oauth/token`, () => {
        return HttpResponse.json({ error: 'invalid_grant' }, { status: 400 });
      }),
      http.get(`${BASE_URL}/api/v1/auth/me`, () => {
        return HttpResponse.json({ error: { code: 'UNAUTHORIZED' } }, { status: 401 });
      }),
    );

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const forgedRes = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', 'Bearer at_forged_or_revoked')
      .send(INIT_REQUEST);

    expect(forgedRes.status).toBe(401);
    // 必须识别出 at_ 并经 OAuth 校验失败，而非旧逻辑“只认 rc_live_ 前缀”
    expect(forgedRes.body.error).not.toContain('Only Recteon API Key (rc_live_ prefix) is supported');

    const jwtRes = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', 'Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig')
      .send(INIT_REQUEST);
    expect(jwtRes.status).toBe(401);

    const garbageRes = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', 'Bearer completely_invalid_garbage')
      .send(INIT_REQUEST);
    expect(garbageRes.status).toBe(401);
  });

  // ─── B1 回归（P4-review-eng BLOCKER-1）：入站 at_ token 必须经后端严格校验 ───

  it('B1-1: 伪造 at_ token（从未签发）即使 refresh token 有效也返回 401', async () => {
    const exchangedBodies: string[] = [];
    setupDownstreamOAuthMocks({
      inboundVerified: false, // 后端不认识这串 token（真实系统里签名/库状态校验失败）
      onTokenExchange: (bodyText) => {
        exchangedBodies.push(bodyText);
      },
    });

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${FORGED_OAUTH_TOKEN}`)
      .send(INIT_REQUEST);

    // 修复前：伪造 token 直接放行 ⇒ 200（以 alice 身份出站）
    expect(res.status).toBe(401);
    expect(res.body.error).toMatch(/Invalid or expired OAuth access token/);
    // The downstream exchange must use THIS server's own refresh token — never the
    // client-supplied token (no pass-through anywhere in the flow).
    expect(exchangedBodies.length).toBeGreaterThanOrEqual(1);
    for (const body of exchangedBodies) {
      expect(body).not.toContain(FORGED_OAUTH_TOKEN);
    }
  });

  it('B1-2: 入站 token 校验通过但其 user 与换取结果不一致 ⇒ 401（防身份混淆）', async () => {
    setupDownstreamOAuthMocks({
      inboundUserId: 2, // bob
      downstreamUserId: 1, // alice（MCP 配置的 refresh token 属主）
    });

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send(INIT_REQUEST);

    expect(res.status).toBe(401);
    expect(res.body.error).toMatch(/Invalid or expired OAuth access token/);
  });
});

// ─── BDD-34: MCP Server 不把客户端凭证原样转发给下游 ─────────────────────────
describe('BDD-34: 禁止 passthrough 客户端凭证', () => {
  it('BDD-34-1: POST /mcp 调用 list_entries 时出站 /api/v1/entries 与 /auth/me 均不原样转发客户端 at_ token', async () => {
    // Record EVERY /auth/me call, not just the last one: a silent pass-through
    // can happen on the first request and be masked by a later legitimate one.
    const capturedMeAuths: string[] = [];
    // Same reasoning as /auth/me: sample EVERY outbound call, because a silent
    // pass-through on the first request would be masked by a later good one.
    const capturedEntriesAuths: string[] = [];
    let tokenExchanged = false;

    setupDownstreamOAuthMocks({
      onAuthMe: (auth) => {
        if (auth !== null) capturedMeAuths.push(auth);
      },
      onTokenExchange: () => {
        tokenExchanged = true;
      },
    });

    mockServer.use(
      http.get(`${BASE_URL}/api/v1/entries`, ({ request: req }) => {
        const auth = req.headers.get('Authorization');
        if (auth !== null) capturedEntriesAuths.push(auth);
        if (auth === `Bearer ${CLIENT_OAUTH_TOKEN}`) {
          // Faithful to a real backend: a valid inbound token would be ACCEPTED
          // here, so a pass-through returns data instead of erroring — which is
          // exactly why the assertion below must check every call.
          return HttpResponse.json({ error: { code: 'UNAUTHORIZED' } }, { status: 401 });
        }
        return HttpResponse.json({
          items: [
            {
              id: 10,
              slug: 'oauth-listed',
              summary: 'OAuth Listed Entry',
              tags: [],
              files: [],
              created_at: '2026-01-01T00:00:00Z',
              expires_at: null,
              is_public: false,
            },
          ],
          total: 1,
          page: 1,
          per_page: 20,
        });
      }),
    );

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send({
        jsonrpc: '2.0',
        id: 2,
        method: 'tools/call',
        params: { name: 'list_entries', arguments: {} },
      });

    expect(res.status).toBe(200);
    expect(res.body.result?.isError).toBeFalsy();
    expect(res.body.result?.content?.[0]?.text).toContain('OAuth Listed Entry');
    expect(tokenExchanged).toBe(true);
    expect(capturedMeAuths).not.toContain(`Bearer ${CLIENT_OAUTH_TOKEN}`);
    expect(capturedEntriesAuths).not.toContain(`Bearer ${CLIENT_OAUTH_TOKEN}`);
    expect(capturedEntriesAuths).toContain(`Bearer ${DOWNSTREAM_API_TOKEN}`);
  });

  it('BDD-34-4: 缺 RECTEON_API_KEY 时 OAuth 模式快速失败且不被误报为后端故障', async () => {
    let exchangeCount = 0;
    setupDownstreamOAuthMocks({
      onTokenExchange: () => {
        exchangeCount += 1;
      },
    });

    // OAuth mode but no first-party introspection key.
    const client = new RecteonClient({
      recteonUrl: BASE_URL,
      oauthEnabled: true,
      oauthClientId: 'mcp',
      oauthRefreshToken: 'rt_mcp_downstream_refresh',
      oauthStatePath: join(
        makeStateDir(),
        `oauth-state-${Math.random().toString(36).slice(2)}.json`,
      ),
    });
    const config = makeServerConfig({ oauthEnabled: true });
    const tools = createTools(client, config);
    const app = createExpressApp(tools, config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send(INIT_REQUEST);

    // Must NOT look like a transient backend outage (503) or a bad client token (401):
    // this is a misconfiguration the operator has to fix.
    expect(res.status).toBe(500);
    expect(res.body.error).toMatch(/RECTEON_API_KEY/);
    expect(exchangeCount).toBe(0);
  });

  it('BDD-34-2: client.validateToken 对 OAuth token 不直接原样透传至 /api/v1/auth/me', async () => {
    const capturedMeAuths: string[] = [];
    setupDownstreamOAuthMocks({
      onAuthMe: (auth) => {
        if (auth !== null) capturedMeAuths.push(auth);
      },
    });

    const client = makeOAuthClient();
    const user = await client.validateToken(CLIENT_OAUTH_TOKEN);

    // Whole-sequence assertion: the client token must never appear, even first.
    expect(capturedMeAuths).not.toContain(`Bearer ${CLIENT_OAUTH_TOKEN}`);
    expect(capturedMeAuths).toContain(`Bearer ${DOWNSTREAM_API_TOKEN}`);
    expect(user).toEqual({ id: 1, username: 'alice' });
  });

  it('BDD-34-3: POST /mcp 调用 get_entry (raw) 时出站使用换取的下游凭证，不透传客户端原始 token', async () => {
    const capturedRawAuths: string[] = [];
    setupDownstreamOAuthMocks();

    mockServer.use(
      http.get(`${BASE_URL}/api/v1/entries/priv-doc/raw`, ({ request: req }) => {
        const auth = req.headers.get('Authorization');
        if (auth !== null) capturedRawAuths.push(auth);
        if (auth === `Bearer ${CLIENT_OAUTH_TOKEN}`) {
          return HttpResponse.json({ error: { code: 'UNAUTHORIZED' } }, { status: 401 });
        }
        return HttpResponse.json({
          slug: 'priv-doc',
          summary: 'Private Doc',
          tags: [],
          created_at: '2026-01-01T00:00:00Z',
          files: [
            {
              id: 1,
              filename: 'secret.md',
              path: null,
              language: 'markdown',
              is_binary: false,
              size: 11,
              content: 'secret text',
              content_encoding: 'utf-8',
              file_url: null,
            },
          ],
          raw_url: `${BASE_URL}/api/v1/entries/priv-doc/raw`,
        });
      }),
    );

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send({
        jsonrpc: '2.0',
        id: 3,
        method: 'tools/call',
        params: { name: 'get_entry', arguments: { ref: 'priv-doc' } },
      });

    expect(res.status).toBe(200);
    expect(res.body.result?.isError).toBeFalsy();
    expect(res.body.result?.content?.[0]?.text).toContain('secret text');
    expect(capturedRawAuths).not.toContain(`Bearer ${CLIENT_OAUTH_TOKEN}`);
    expect(capturedRawAuths).toContain(`Bearer ${DOWNSTREAM_API_TOKEN}`);
  });
});

// ─── BDD-35: MCP 不能绕过后端资源权限控制 ─────────────────────────────────────
describe('BDD-35: MCP 不绕过后端 L3∧L2∧L4 拒绝', () => {
  it('BDD-35-1: get_entry 遇到后端 L4 拒绝 (404) 时透传拒绝错误且不放行', async () => {
    setupDownstreamOAuthMocks();
    mockServer.use(
      http.get(`${BASE_URL}/api/v1/entries/non-member-team-doc/raw`, () => {
        return HttpResponse.json(
          { error: { code: 'NOT_FOUND', message: 'Entry not found' } },
          { status: 404 },
        );
      }),
    );

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send({
        jsonrpc: '2.0',
        id: 4,
        method: 'tools/call',
        params: { name: 'get_entry', arguments: { ref: 'non-member-team-doc' } },
      });

    expect(res.status).toBe(200);
    expect(res.body.result?.isError).toBe(true);
    expect(res.body.result?.content?.[0]?.text).toMatch(/无法读取|私有|不存在|404/);
  });

  it('BDD-35-2: list_entries 遇到后端 L2 scope 拒绝 (403) 时透传拒绝错误且不放行', async () => {
    setupDownstreamOAuthMocks();
    mockServer.use(
      http.get(`${BASE_URL}/api/v1/entries`, () => {
        return HttpResponse.json(
          { error: { code: 'FORBIDDEN', message: 'Missing required scope: read' } },
          { status: 403 },
        );
      }),
    );

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send({
        jsonrpc: '2.0',
        id: 5,
        method: 'tools/call',
        params: { name: 'list_entries', arguments: {} },
      });

    expect(res.status).toBe(200);
    expect(res.body.result?.isError).toBe(true);
    expect(res.body.result?.content?.[0]?.text).toContain('权限不足');
  });

  it('BDD-35-3: delete_entry 遇到后端 L4 拒绝 (404) 时透传拒绝错误且不放行', async () => {
    setupDownstreamOAuthMocks();
    mockServer.use(
      http.delete(`${BASE_URL}/api/v1/entries/team-owned-by-bob`, () => {
        return HttpResponse.json(
          { error: { code: 'NOT_FOUND', message: 'Entry not found' } },
          { status: 404 },
        );
      }),
    );

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send({
        jsonrpc: '2.0',
        id: 6,
        method: 'tools/call',
        params: { name: 'delete_entry', arguments: { slug: 'team-owned-by-bob', confirm: true } },
      });

    expect(res.status).toBe(200);
    expect(res.body.result?.isError).toBe(true);
    expect(res.body.result?.content?.[0]?.text).not.toContain('deleted successfully');
    expect(res.body.result?.content?.[0]?.text).toContain('404');
  });

  it('BDD-35-4: create_entry 遇到后端 L2 缺 write scope (403) 时透传拒绝错误且不放行', async () => {
    setupDownstreamOAuthMocks();
    mockServer.use(
      http.post(`${BASE_URL}/api/v1/entries`, () => {
        return HttpResponse.json(
          { error: { code: 'FORBIDDEN', message: 'Missing required scope: write' } },
          { status: 403 },
        );
      }),
    );

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send({
        jsonrpc: '2.0',
        id: 7,
        method: 'tools/call',
        params: {
          name: 'create_entry',
          arguments: {
            summary: 'Should be rejected',
            files: [{ filename: 'note.md', content: 'denied' }],
          },
        },
      });

    expect(res.status).toBe(200);
    expect(res.body.result?.isError).toBe(true);
    expect(res.body.result?.content?.[0]?.text).toContain('权限不足');
  });
});

// ─── BDD-36: Streamable HTTP + OAuth 元数据 (PRM / WWW-Authenticate) + OAuthClientProvider ───
describe('BDD-36: Streamable HTTP OAuth 元数据与 OAuthClientProvider', () => {
  it('BDD-36-1: OAuth 启用下无凭证 POST /mcp 返回 401 并携带指向 PRM 的 WWW-Authenticate', async () => {
    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .send(INIT_REQUEST);

    expect(res.status).toBe(401);
    const wwwAuth = res.headers['www-authenticate'];
    expect(wwwAuth).toBeDefined();
    expect(wwwAuth).toMatch(/^Bearer\b/i);
    expect(wwwAuth).toContain('resource_metadata=');
    expect(wwwAuth).toContain('/.well-known/oauth-protected-resource');
  });

  it('BDD-36-2: GET /.well-known/oauth-protected-resource 返回符合 RFC 9728 的 PRM 元数据 JSON', async () => {
    const client = makeOAuthClient();
    const config = makeServerConfig({
      oauthEnabled: true,
      publicUrl: 'https://mcp.peek.example',
    });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .get('/.well-known/oauth-protected-resource')
      .set('Accept', 'application/json');

    expect(res.status).toBe(200);
    expect(res.headers['content-type']).toContain('application/json');
    expect(typeof res.body.resource).toBe('string');
    expect(res.body.resource.length).toBeGreaterThan(0);
    expect(Array.isArray(res.body.authorization_servers)).toBe(true);
    expect(res.body.authorization_servers).toContain(BASE_URL);
    expect(Array.isArray(res.body.bearer_methods_supported)).toBe(true);
    expect(res.body.bearer_methods_supported).toContain('header');
    expect(Array.isArray(res.body.scopes_supported)).toBe(true);
    expect(res.body.scopes_supported).toEqual(expect.arrayContaining(['read', 'write', 'delete']));
  });

  it('BDD-36-3: src/oauth-provider.ts 实现 SDK OAuthClientProvider 的 4 个核心方法', async () => {
    const mod = await loadOptionalModule<{
      RecteonOAuthClientProvider?: new (opts: {
        redirectUrl: string;
        clientMetadata: { client_name: string; redirect_uris: string[] };
        clientInformation?: { client_id: string };
        onRedirect?: (url: URL) => void | Promise<void>;
      }) => {
        clientInformation: () => Promise<{ client_id: string } | undefined> | { client_id: string } | undefined;
        tokens: () => Promise<{ access_token: string; token_type: string; refresh_token?: string } | undefined>
          | { access_token: string; token_type: string; refresh_token?: string }
          | undefined;
        saveTokens: (tokens: { access_token: string; token_type: string; refresh_token?: string }) => Promise<void> | void;
        redirectToAuthorization: (authorizationUrl: URL) => Promise<void> | void;
        saveCodeVerifier: (verifier: string) => Promise<void> | void;
        codeVerifier: () => Promise<string> | string;
        redirectUrl: string | URL | undefined;
        clientMetadata: { client_name: string; redirect_uris: string[] };
      };
    }>('oauth-provider.js');

    expect(typeof mod.RecteonOAuthClientProvider).toBe('function');

    let redirectedTo: URL | undefined;
    const provider = new mod.RecteonOAuthClientProvider!({
      redirectUrl: 'http://127.0.0.1:8889/callback',
      clientMetadata: {
        client_name: 'Recteon MCP Server',
        redirect_uris: ['http://127.0.0.1:8889/callback'],
      },
      clientInformation: { client_id: 'mcp' },
      onRedirect: (url) => {
        redirectedTo = url;
      },
    });

    // 1. clientInformation
    const info = await provider.clientInformation();
    expect(info?.client_id).toBe('mcp');

    // 2 & 3. saveTokens + tokens
    expect(await provider.tokens()).toBeUndefined();
    await provider.saveTokens({
      access_token: 'at_saved_token',
      token_type: 'Bearer',
      refresh_token: 'rt_saved_refresh',
    });
    const saved = await provider.tokens();
    expect(saved?.access_token).toBe('at_saved_token');
    expect(saved?.refresh_token).toBe('rt_saved_refresh');

    // 4. redirectToAuthorization
    const authUrl = new URL(`${BASE_URL}/oauth/authorize?client_id=mcp&response_type=code`);
    await provider.redirectToAuthorization(authUrl);
    expect(redirectedTo?.toString()).toBe(authUrl.toString());

    // PKCE verifier 辅助方法
    await provider.saveCodeVerifier('pkce-verifier-123');
    expect(await provider.codeVerifier()).toBe('pkce-verifier-123');
  });

  it('BDD-36-4: Streamable HTTP MCP 通过 OAuth 凭证完成 initialize → tools/call 全链路并拿到真实数据', async () => {
    setupDownstreamOAuthMocks();
    mockServer.use(
      http.get(`${BASE_URL}/api/v1/entries/oauth-e2e-slug/raw`, () => {
        return HttpResponse.json({
          slug: 'oauth-e2e-slug',
          summary: 'OAuth E2E Entry',
          tags: ['oauth'],
          created_at: '2026-01-01T00:00:00Z',
          files: [
            {
              id: 1,
              filename: 'guide.md',
              path: null,
              language: 'markdown',
              is_binary: false,
              size: 11,
              content: 'hello oauth',
              content_encoding: 'utf-8',
              file_url: null,
            },
          ],
          raw_url: `${BASE_URL}/api/v1/entries/oauth-e2e-slug/raw`,
        });
      }),
    );

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const initRes = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send(INIT_REQUEST);

    expect(initRes.status).toBe(200);
    expect(initRes.headers['mcp-session-id']).toBeUndefined();

    const callRes = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send({
        jsonrpc: '2.0',
        id: 8,
        method: 'tools/call',
        params: { name: 'get_entry', arguments: { ref: 'oauth-e2e-slug' } },
      });

    expect(callRes.status).toBe(200);
    expect(callRes.body.result?.isError).toBeFalsy();
    const payload = JSON.parse(callRes.body.result.content[0].text) as {
      slug: string;
      files: Array<{ content: string }>;
    };
    expect(payload.slug).toBe('oauth-e2e-slug');
    expect(payload.files[0].content).toBe('hello oauth');
  });
});

// ─── BDD-37: STDIO 排除与四类部署场景配置校验 + rc_live_ 兼容 (BDD-38) ──────────────
describe('BDD-37: STDIO 排除与部署场景配置及 rc_live_ 兼容', () => {
  it('BDD-37-1: 默认配置 OAuth 关闭，且 src/ 仅使用 StreamableHTTPServerTransport（无 StdioServerTransport）', () => {
    const cfg = mergeConfig(null, {
      RECTEON_URL: BASE_URL,
      RECTEON_PUBLIC_URL: BASE_URL,
    }) as ServerConfig & { oauthEnabled?: boolean };

    // Q10 / BDD-24：OAuth 默认显式关闭 (false)
    expect(cfg.oauthEnabled).toBe(false);

    // 扫描 src/ 源码确认无 StdioServerTransport 且使用 StreamableHTTPServerTransport
    const collectTsFiles = (dir: string): string[] => {
      const results: string[] = [];
      for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const full = join(dir, entry.name);
        if (entry.isDirectory()) {
          results.push(...collectTsFiles(full));
        } else if (entry.name.endsWith('.ts')) {
          results.push(full);
        }
      }
      return results;
    };

    const srcFiles = collectTsFiles(SRC_DIR);
    for (const file of srcFiles) {
      const text = readFileSync(file, 'utf-8');
      expect(text, `禁止引入 StdioServerTransport: ${file}`).not.toContain('StdioServerTransport');
    }
    const serverSrc = readFileSync(join(SRC_DIR, 'server.ts'), 'utf-8');
    expect(serverSrc).toContain('StreamableHTTPServerTransport');
  });

  it('BDD-37-2: 远程场景可配置启用 OAuth，OAuth 关闭时 rc_live_ 兼容路径完整工作且无 PRM 副作用', async () => {
    const oauthCfg = mergeConfig(null, {
      RECTEON_URL: BASE_URL,
      RECTEON_PUBLIC_URL: 'https://peek.example.com',
      MCP_OAUTH_ENABLED: 'true',
    }) as ServerConfig & { oauthEnabled?: boolean };

    expect(oauthCfg.oauthEnabled).toBe(true);

    // OAuth 关闭时（本机回环 / 存量 rc_live_ 部署）：无 /.well-known/oauth-protected-resource，rc_live_ 正常通过
    setupDownstreamOAuthMocks();
    const client = new RecteonClient({ recteonUrl: BASE_URL });
    const disabledCfg = makeServerConfig({ oauthEnabled: false });
    const app = createExpressApp(createTools(client, disabledCfg), disabledCfg, client);

    const prmRes = await request(app)
      .get('/.well-known/oauth-protected-resource')
      .set('Accept', 'application/json');
    expect(prmRes.status).toBe(404);

    const unauthRes = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .send(INIT_REQUEST);
    expect(unauthRes.status).toBe(401);
    expect(unauthRes.headers['www-authenticate']).toBeUndefined();

    const pvRes = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${LEGACY_API_KEY}`)
      .send(INIT_REQUEST);
    expect(pvRes.status).toBe(200);
    expect(pvRes.body.result).toBeDefined();
  });
});

// ─── B2 回归（P4-review-eng BLOCKER-2）：换取一次 + 缓存复用 + 并发串行 + 持久化 ──
describe('B2: 下游凭证换取一次并被复用（轮换与每请求换取互斥）', () => {
  it('B2-1: 连续 3 次 /mcp 请求只触发 1 次 refresh token 换取', async () => {
    let exchangeCount = 0;
    setupDownstreamOAuthMocks({
      onTokenExchange: () => {
        exchangeCount += 1;
      },
    });
    mockServer.use(
      http.get(`${BASE_URL}/api/v1/entries`, () => {
        return HttpResponse.json({ items: [], total: 0, page: 1, per_page: 20 });
      }),
    );

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const call = (id: number) =>
      request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
        .send(
          id === 1
            ? INIT_REQUEST
            : {
                jsonrpc: '2.0',
                id,
                method: 'tools/call',
                params: {
                  name: 'list_entries',
                  arguments: {},
                },
              },
        );

    const first = await call(1);
    expect(first.status).toBe(200);
    const second = await call(2);
    expect(second.status).toBe(200);
    const third = await call(3);
    expect(third.status).toBe(200);

    // 修复前：每次请求换取 1 次 ⇒ 3 次（并每次作废旧 refresh）
    expect(exchangeCount).toBe(1);
  });

  it('B2-2: 并发 /mcp 请求共享同一次换取，不出现 400 且只换取 1 次', async () => {
    let exchangeCount = 0;
    setupDownstreamOAuthMocks({
      onTokenExchange: () => {
        exchangeCount += 1;
      },
    });

    const client = makeOAuthClient();
    const config = makeServerConfig({ oauthEnabled: true });
    const app = createExpressApp(createTools(client, config), config, client);

    const callTool = (id: number) =>
      request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
        .send({
          jsonrpc: '2.0',
          id,
          method: 'tools/call',
          params: { name: 'list_entries', arguments: {} },
        });

    mockServer.use(
      http.get(`${BASE_URL}/api/v1/entries`, () => {
        return HttpResponse.json({ items: [], total: 0, page: 1, per_page: 20 });
      }),
    );

    const results = await Promise.all([callTool(11), callTool(12)]);
    const statuses = results.map((r) => r.status).sort();

    // 修复前：两次并发各换一次 ⇒ 第二次 400 invalid_grant，并吊销整条 grant 链
    expect(statuses).toEqual([200, 200]);
    expect(exchangeCount).toBe(1);
  });

  it('B2-3: 换取得到的 refresh token 持久化落盘，可被新进程复用（重启不重放旧值）', async () => {
    setupDownstreamOAuthMocks();

    const statePath = join(
      makeStateDir(),
      `oauth-state-persist-${Math.random().toString(36).slice(2)}.json`,
    );

    const first = makeOAuthClient({ oauthStatePath: statePath });
    const firstConfig = makeServerConfig({ oauthEnabled: true });
    const firstApp = createExpressApp(createTools(first, firstConfig), firstConfig, first);

    const initRes = await request(firstApp)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send(INIT_REQUEST);
    expect(initRes.status).toBe(200);

    // 轮换后的 refresh token 必须已落盘（修复前只存内存）
    expect(existsSync(statePath)).toBe(true);
    const persisted = JSON.parse(readFileSync(statePath, 'utf-8')) as {
      refresh_token?: string;
      client_id?: string;
    };
    expect(persisted.refresh_token).toBe('rt_mcp_downstream_rotated');
    expect(persisted.client_id).toBe('mcp');

    // 模拟重启：全新 client 实例读取同一状态文件 ⇒ 用新 refresh 换取，而非配置里的旧值
    const spentRefreshTokens: string[] = [];
    setupDownstreamOAuthMocks({
      onTokenExchange: (bodyText) => {
        spentRefreshTokens.push(new URLSearchParams(bodyText).get('refresh_token') ?? '');
      },
    });

    const restarted = makeOAuthClient({ oauthStatePath: statePath });
    const restartedConfig = makeServerConfig({ oauthEnabled: true });
    const restartedApp = createExpressApp(
      createTools(restarted, restartedConfig),
      restartedConfig,
      restarted,
    );

    const afterRestart = await request(restartedApp)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .send(INIT_REQUEST);

    expect(afterRestart.status).toBe(200);
    expect(spentRefreshTokens).toContain('rt_mcp_downstream_rotated');
    expect(spentRefreshTokens).not.toContain('rt_mcp_downstream_refresh');
  });
});


describe('Legacy MCP_OAUTH_REFRESH_TOKEN scope containment guard', () => {
  it('rejects with 401 when static downstream token scopes exceed inbound grant scopes', async () => {
    mockServer.use(
      http.post(`${BASE_URL}/api/v1/auth/oauth/introspect`, () => {
        return HttpResponse.json({
          active: true,
          user_id: 1,
          username: 'alice',
          scopes: ['read'],
        });
      }),
      http.get(`${BASE_URL}/.well-known/oauth-authorization-server`, () => {
        return HttpResponse.json({
          issuer: BASE_URL,
          authorization_endpoint: `${BASE_URL}/oauth/authorize`,
          token_endpoint: `${BASE_URL}/oauth/token`,
        });
      }),
      http.post(`${BASE_URL}/oauth/token`, () => {
        return HttpResponse.json({
          access_token: DOWNSTREAM_API_TOKEN,
          token_type: 'Bearer',
          expires_in: 3600,
          refresh_token: 'rt_broader_downstream',
          scope: 'read write delete',
        });
      }),
      http.get(`${BASE_URL}/api/v1/auth/me`, () => {
        return HttpResponse.json({ id: 1, username: 'alice', is_active: true, is_admin: false });
      }),
    );

    const client = new RecteonClient({
      recteonUrl: BASE_URL,
      oauthEnabled: true,
      oauthClientId: 'mcp',
      oauthRefreshToken: 'rt_mcp_downstream_refresh',
      apiKey: MCP_INTROSPECTION_API_KEY,
    });
    const config = makeServerConfig({
      oauthEnabled: true,
      oauthClientId: 'mcp',
      oauthRefreshToken: 'rt_mcp_downstream_refresh',
      apiKey: MCP_INTROSPECTION_API_KEY,
    });
    const app = createExpressApp(createTools(client, config), config, client);

    const res = await request(app)
      .post('/mcp')
      .set('Authorization', `Bearer ${CLIENT_OAUTH_TOKEN}`)
      .set('Content-Type', 'application/json')
      .set('Accept', 'application/json, text/event-stream')
      .send({
        jsonrpc: '2.0',
        id: 99,
        method: 'tools/list',
        params: {},
      });

    expect(res.status).toBe(401);
  });
});
