import { describe, it, expect, beforeAll, afterAll, afterEach } from 'vitest';
import { AsyncLocalStorage } from 'async_hooks';
import request from 'supertest';
import { createExpressApp, createMCPServer } from '../src/server.js';
import { RecteonClient } from '../src/client.js';
import { createTools } from '../src/tools/index.js';
import type { SessionContext as BaseSessionContext } from '../src/types.js';
import type { ServerConfig } from '../src/config.js';

type SessionContext = BaseSessionContext;

type ServerConfigWithNamespaces = ServerConfig & {
  pathNamespaces: Record<string, Record<string, string>>;
};

function makeConfig(
  mode: 'local' | 'remote',
  allowedPaths: string[] = [],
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
    trustAllPaths: false,
    pathNamespaces,
  };
}

const VALID_TOKEN = 'rc_live_valid_test_key';
const INVALID_TOKEN = 'rc_live_invalid_key';

function createTestApp() {
  const client = new RecteonClient({ recteonUrl: 'http://localhost:8080' });

  client.validateToken = async (token: string) => {
    if (token === VALID_TOKEN) {
      return { id: 1, username: 'alice' };
    }
    return null;
  };

  client.ping = async () => true;

  const tools = createTools(client, makeConfig('remote'));
  const app = createExpressApp(tools, {
    recteonUrl: 'http://localhost:8080',
    publicUrl: 'http://localhost:8080',
    port: 33333,
    host: '0.0.0.0',
    corsOrigins: ['*'],
    logLevel: 'info',
    pathNamespaces: {},
  }, client);

  return { app, client };
}

const INIT_REQUEST = {
  jsonrpc: '2.0',
  id: 1,
  method: 'initialize',
  params: {
    protocolVersion: '2025-03-26',
    capabilities: {},
    clientInfo: { name: 'test', version: '1.0' },
  },
};

describe('Streamable HTTP Server', () => {
  let app: ReturnType<typeof createTestApp>['app'];
  let client: ReturnType<typeof createTestApp>['client'];

  beforeAll(() => {
    ({ app, client } = createTestApp());
  });

  describe('POST /mcp - Authentication', () => {
    it('should reject initialize without Authorization header', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .send(INIT_REQUEST)
        .expect(401);
      expect(res.body.error).toContain('API Key');
    });

    it('should reject initialize with empty Authorization', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', '')
        .send(INIT_REQUEST)
        .expect(401);
      expect(res.body.error).toContain('rc_live_');
    });

    it('should reject JWT token (eyJ prefix)', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', 'Bearer eyJhbGciOiJIUzI1NiJ9.test.test')
        .send(INIT_REQUEST)
        .expect(401);
      expect(res.body.error).toContain('rc_live_');
    });

    it('should reject non-rc_live_ token', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', 'Bearer random_string')
        .send(INIT_REQUEST)
        .expect(401);
      expect(res.body.error).toContain('rc_live_');
    });

    it('should reject rc_live_ token that fails Recteon validation', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${INVALID_TOKEN}`)
        .send(INIT_REQUEST)
        .expect(401);
      expect(res.body.error).toContain('Invalid');
    });

    it('should return 503 when Recteon is unreachable during validation', async () => {
      client.validateToken = async () => {
        throw new Error('Recteon connection timeout during token validation');
      };

      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${VALID_TOKEN}`)
        .send(INIT_REQUEST)
        .expect(503);
      expect(res.body.error).toContain('unreachable');

      client.validateToken = async (token: string) => {
        if (token === VALID_TOKEN) return { id: 1, username: 'alice' };
        return null;
      };
    });
  });

  describe('POST /mcp - Stateless mode', () => {
    it('should successfully initialize and NOT return mcp-session-id (stateless)', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${VALID_TOKEN}`)
        .send(INIT_REQUEST);

      expect(res.status).toBe(200);
      expect(res.headers['mcp-session-id']).toBeUndefined();
      expect(res.body.jsonrpc).toBe('2.0');
      expect(res.body.result).toBeDefined();
    });

    it('should handle tools/list without prior initialize (stateless)', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${VALID_TOKEN}`)
        .send({
          jsonrpc: '2.0',
          id: 2,
          method: 'tools/list',
          params: {},
        });
      // Stateless: each request is independent, tools/list should work
      expect(res.status).toBe(200);
    });

    it('should authenticate on every request independently', async () => {
      // First request - valid
      const res1 = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${VALID_TOKEN}`)
        .send(INIT_REQUEST);
      expect(res1.status).toBe(200);

      // Second request - invalid key (no session to reuse)
      const res2 = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${INVALID_TOKEN}`)
        .send(INIT_REQUEST);
      expect(res2.status).toBe(401);
    });

    it('should ignore stale mcp-session-id header (stateless)', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${VALID_TOKEN}`)
        .set('mcp-session-id', 'stale-session-id-from-previous-server-instance')
        .send(INIT_REQUEST);
      // Stateless: session-id header is ignored, request succeeds
      expect(res.status).toBe(200);
    });
  });

  describe('DELETE /mcp - Stateless acknowledgement', () => {
    it('should return 200 regardless of session-id (stateless)', async () => {
      const res = await request(app)
        .delete('/mcp')
        .set('mcp-session-id', 'any-session-id')
        .expect(200);
      expect(res.body.ok).toBe(true);
    });

    it('should return 200 for DELETE without session-id header', async () => {
      const res = await request(app)
        .delete('/mcp')
        .expect(200);
      expect(res.body.ok).toBe(true);
    });
  });

  describe('GET /mcp', () => {
    it('should return 405 (SSE streaming not yet implemented)', async () => {
      await request(app)
        .get('/mcp')
        .expect(405);
    });
  });

  describe('Health Check', () => {
    it('should return 200 for /health without auth', async () => {
      const res = await request(app)
        .get('/health')
        .expect(200);
      expect(res.body.status).toBe('ok');
    });

    it('should return 503 when Recteon is unreachable', async () => {
      client.ping = async () => false;

      const res = await request(app)
        .get('/health')
        .expect(503);
      expect(res.body.status).toBe('degraded');

      client.ping = async () => true;
    });
  });

  describe('Full request lifecycle (stateless)', () => {
    it('should complete initialize → tools/list lifecycle without session', async () => {
      const initRes = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${VALID_TOKEN}`)
        .send(INIT_REQUEST);

      expect(initRes.status).toBe(200);
      expect(initRes.headers['mcp-session-id']).toBeUndefined();

      // List tools — each request is independent, no session needed
      const listRes = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${VALID_TOKEN}`)
        .send({
          jsonrpc: '2.0',
          id: 2,
          method: 'tools/list',
          params: {},
        });

      expect(listRes.status).toBe(200);
      expect(listRes.body.result.tools).toBeDefined();
      expect(listRes.body.result.tools.length).toBeGreaterThan(0);

      // DELETE acknowledges gracefully (no session to terminate)
      await request(app)
        .delete('/mcp')
        .expect(200);
    });
  });

  describe('Multi-user session isolation', () => {
    it('should maintain separate AsyncLocalStorage contexts for concurrent sessions', async () => {
      const sessionContext = new AsyncLocalStorage<SessionContext>();

      const aliceCtx: SessionContext = { userToken: 'rc_live_alice', userId: 1, username: 'alice' };
      const bobCtx: SessionContext = { userToken: 'rc_live_bob', userId: 2, username: 'bob' };

      let aliceCaptured: string | undefined;
      let bobCaptured: string | undefined;

      await Promise.all([
        sessionContext.run(aliceCtx, async () => {
          await new Promise(r => setTimeout(r, 10));
          aliceCaptured = sessionContext.getStore()?.userToken;
        }),
        sessionContext.run(bobCtx, async () => {
          await new Promise(r => setTimeout(r, 5));
          bobCaptured = sessionContext.getStore()?.userToken;
        }),
      ]);

      expect(aliceCaptured).toBe('rc_live_alice');
      expect(bobCaptured).toBe('rc_live_bob');
    });

    it('should not leak context between sequential sessions', async () => {
      const sessionContext = new AsyncLocalStorage<SessionContext>();

      const aliceCtx: SessionContext = { userToken: 'rc_live_alice', userId: 1, username: 'alice' };
      const bobCtx: SessionContext = { userToken: 'rc_live_bob', userId: 2, username: 'bob' };

      sessionContext.run(aliceCtx, () => {
        expect(sessionContext.getStore()?.userToken).toBe('rc_live_alice');
      });

      expect(sessionContext.getStore()).toBeUndefined();

      sessionContext.run(bobCtx, () => {
        expect(sessionContext.getStore()?.userToken).toBe('rc_live_bob');
      });

      expect(sessionContext.getStore()).toBeUndefined();
    });
  });

  describe('Origin header validation', () => {
    it('should reject requests with invalid Origin header', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Origin', 'https://evil.example.com')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${VALID_TOKEN}`)
        .send(INIT_REQUEST)
        .expect(403);
      expect(res.body.error).toContain('Origin');
    });

    it('should allow requests with localhost Origin', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Origin', 'http://localhost:3000')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${VALID_TOKEN}`)
        .send(INIT_REQUEST);

      expect(res.status).toBe(200);
    });

    it('should allow requests without Origin header', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${VALID_TOKEN}`)
        .send(INIT_REQUEST);

      expect(res.status).toBe(200);
    });
  });

  describe('CORS headers', () => {
    it('should not return mcp-session-id in stateless mode', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${VALID_TOKEN}`)
        .send(INIT_REQUEST);

      expect(res.status).toBe(200);
      expect(res.headers['mcp-session-id']).toBeUndefined();
    });
  });

  describe('Dual mode tools (regression)', () => {
    it('should expose correct tools for remote mode', async () => {
      const remoteClient = new RecteonClient({ recteonUrl: 'http://localhost:8080' });
      remoteClient.ping = async () => true;
      const tools = createTools(remoteClient, makeConfig('remote'));
      const toolNames = tools.map(t => t.name);

      expect(toolNames).toContain('create_entry');
      expect(toolNames).toContain('create_upload_session');
      expect(toolNames).toContain('create_download_session');
      expect(toolNames).toContain('append_files');
      expect(toolNames).toContain('get_entry');
      expect(toolNames).toContain('list_entries');
      expect(toolNames).toContain('delete_entry');
      expect(toolNames).not.toContain('publish_files');
    });

    it('should expose correct tools for local mode', async () => {
      const localClient = new RecteonClient({ recteonUrl: 'http://localhost:8080' });
      localClient.ping = async () => true;
      const tools = createTools(localClient, makeConfig('local', ['/tmp']));
      const toolNames = tools.map(t => t.name);

      expect(toolNames).toContain('publish_files');
      expect(toolNames).toContain('append_files');
      expect(toolNames).toContain('create_entry');
      expect(toolNames).toContain('create_upload_session');
      expect(toolNames).toContain('create_download_session');
      expect(toolNames).toContain('get_entry');
      expect(toolNames).toContain('list_entries');
      expect(toolNames).toContain('delete_entry');
    });
  });
});

// ─── T001: X-Recteon-Namespace header (AC1/AC3/AC4) ─────────────────────────
//
// phase: P3
// task_id: T001
// parent: P2-design.md
// trace_id: T001-P3-20260615
//
// These tests target namespace header handling in server.ts that does NOT exist
// yet. They should all FAIL (assertion failure) until P4 implementation lands.

describe('T001: X-Recteon-Namespace header', () => {
  function createTestAppWithNamespaces(pathNamespaces?: Record<string, Record<string, string>>) {
    const client = new RecteonClient({ recteonUrl: 'http://localhost:8080' });
    client.validateToken = async (token: string) => {
      if (token === VALID_TOKEN) return { id: 1, username: 'alice' };
      return null;
    };
    client.ping = async () => true;

    const tools = createTools(client, makeConfig('remote'));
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
      pathNamespaces: pathNamespaces ?? {},
    };
    const app = createExpressApp(tools, config, client);
    return { app, client };
  }

  it('AC3: unknown namespace header → 400', async () => {
    const { app } = createTestAppWithNamespaces({
      'docker-a': { '/opt/data': '/home/host/d1' },
    });
    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${VALID_TOKEN}`)
      .set('X-Recteon-Namespace', 'docker-c')
      .send(INIT_REQUEST);

    expect(res.status).toBe(400);
    expect(res.body.error).toContain('docker-c');
  });

  it('AC3: unknown namespace 不静默 fallback，返回明确错误', async () => {
    const { app } = createTestAppWithNamespaces({});
    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${VALID_TOKEN}`)
      .set('X-Recteon-Namespace', 'anything')
      .send(INIT_REQUEST);

    expect(res.status).toBe(400);
    expect(res.body.error).toMatch(/unknown.*namespace/i);
  });

  it('AC1: valid namespace header → 请求成功（SessionContext 注入 namespace）', async () => {
    const { app } = createTestAppWithNamespaces({
      'docker-a': { '/opt/data': '/home/host/d1' },
    });
    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${VALID_TOKEN}`)
      .set('X-Recteon-Namespace', 'docker-a')
      .send(INIT_REQUEST);

    expect(res.status).toBe(200);
  });

  it('AC4: 无 namespace header → 不影响现有流程', async () => {
    const { app } = createTestAppWithNamespaces({
      'docker-a': { '/opt/data': '/home/host/d1' },
    });
    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${VALID_TOKEN}`)
      .send(INIT_REQUEST);

    expect(res.status).toBe(200);
  });

  it('AC4: 空白 namespace header → 视为无 namespace', async () => {
    const { app } = createTestAppWithNamespaces({
      'docker-a': { '/opt/data': '/home/host/d1' },
    });
    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${VALID_TOKEN}`)
      .set('X-Recteon-Namespace', '   ')
      .send(INIT_REQUEST);

    expect(res.status).toBe(200);
  });

  it('valid namespace + 无 pathNamespaces 配置 → 400', async () => {
    const { app } = createTestAppWithNamespaces({});
    const res = await request(app)
      .post('/mcp')
      .set('Accept', 'application/json, text/event-stream')
      .set('Authorization', `Bearer ${VALID_TOKEN}`)
      .set('X-Recteon-Namespace', 'docker-a')
      .send(INIT_REQUEST);

    expect(res.status).toBe(400);
  });
});
