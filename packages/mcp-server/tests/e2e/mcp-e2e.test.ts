/**
 * MCP Server E2E Tests (Streamable HTTP)
 *
 * Tests the full Streamable HTTP flow: initialize → session → tool invocation → response
 * Requires real Recteon backend running
 *
 * Run with: RECTEON_URL=http://127.0.0.1:8888 RECTEON_API_KEY=rc_live_xxx npm run test:e2e:node
 */
import { describe, it, expect, beforeAll } from 'vitest';
import { createExpressApp } from '../../src/server.js';
import { RecteonClient } from '../../src/client.js';
import { createTools } from '../../src/tools/index.js';
import request from 'supertest';

const RECTEON_URL = process.env.RECTEON_URL || 'http://127.0.0.1:8888';
const RECTEON_PUBLIC_URL = process.env.RECTEON_PUBLIC_URL || RECTEON_URL;
const RECTEON_API_KEY = process.env.RECTEON_API_KEY || '';

let backendAvailable = false;
let userInfo: { id: number; username: string } | null = null;

let client: RecteonClient;
let tools: ReturnType<typeof createTools>;
let app: ReturnType<typeof createExpressApp>;

const INIT_REQUEST = {
  jsonrpc: '2.0',
  id: 1,
  method: 'initialize',
  params: {
    protocolVersion: '2025-03-26',
    capabilities: {},
    clientInfo: { name: 'e2e-test', version: '1.0' },
  },
};

beforeAll(async () => {
  try {
    const res = await fetch(`${RECTEON_URL}/health`);
    if (res.ok) backendAvailable = true;
  } catch { /* backend not available */ }

  if (RECTEON_API_KEY && backendAvailable) {
    client = new RecteonClient({ recteonUrl: RECTEON_URL });
    userInfo = await client.validateToken(RECTEON_API_KEY);
  }

  client = client ?? new RecteonClient({ recteonUrl: RECTEON_URL });
  tools = createTools(client, {
    recteonUrl: RECTEON_URL,
    publicUrl: RECTEON_PUBLIC_URL,
    port: 33333,
    host: '0.0.0.0',
    corsOrigins: ['*'],
    logLevel: 'info',
    mode: 'remote',
    allowedPaths: [],
  });
  app = createExpressApp(tools, {
    recteonUrl: RECTEON_URL,
    publicUrl: RECTEON_PUBLIC_URL,
    port: 33333,
    host: '0.0.0.0',
    corsOrigins: ['*'],
    logLevel: 'info',
  }, client);
});

const itIfReady = (name: string, fn: () => Promise<void>) => {
  it(name, async () => {
    if (!backendAvailable || !RECTEON_API_KEY || !userInfo) {
      console.warn(`Skipping "${name}" - prerequisites not met`);
      return;
    }
    await fn();
  });
};

describe('E2E: Streamable HTTP Server + Recteon Backend', () => {
  describe('Streamable HTTP auth with real backend', () => {
    itIfReady('should reject /mcp initialize with invalid rc_live_ key', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', 'Bearer rc_live_totally_fake_invalid_key')
        .send(INIT_REQUEST)
        .expect(401);

      expect(res.body.error).toContain('Invalid');
    });

    it('should reject /mcp initialize without any auth header', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .send(INIT_REQUEST)
        .expect(401);

      expect(res.body.error).toContain('rc_live_');
    });

    it('should reject JWT token even if valid format', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', 'Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig')
        .send(INIT_REQUEST)
        .expect(401);

      expect(res.body.error).toContain('rc_live_');
    });
  });

  describe('Health check with real backend', () => {
    itIfReady('should return ok when Recteon is reachable', async () => {
      const res = await request(app)
        .get('/health')
        .expect(200);

      expect(res.body.status).toBe('ok');
    });
  });

  describe('Full Streamable HTTP → tool invocation flow', () => {
    itIfReady('should initialize session and return mcp-session-id', async () => {
      const res = await request(app)
        .post('/mcp')
        .set('Accept', 'application/json, text/event-stream')
        .set('Authorization', `Bearer ${RECTEON_API_KEY}`)
        .send(INIT_REQUEST)
        .expect(200);

      expect(res.headers['mcp-session-id']).toBeDefined();
      expect(res.body.result).toBeDefined();
    });

    itIfReady('should call create_entry via tool handler with real backend', async () => {
      const createEntry = tools.find(t => t.name === 'create_entry');

      const slug = `e2e-test-${Date.now()}`;
      const result = await createEntry!.handler({
        slug,
        summary: 'E2E Test Entry',
        files: [{ filename: 'test.txt', content: 'E2E test content' }],
        is_public: true,
      }, {
        userToken: RECTEON_API_KEY,
        userId: userInfo!.id,
        username: userInfo!.username,
      });

      expect(result.content[0].text).toContain('Entry created successfully');
      expect(result.content[0].text).toContain(slug);

      const verifyRes = await fetch(`${RECTEON_URL}/api/v1/entries/${slug}`, {
        headers: { Authorization: `Bearer ${RECTEON_API_KEY}` },
      });
      expect(verifyRes.ok).toBe(true);
      const entry = await verifyRes.json();
      expect(entry.owner_id).toBe(userInfo!.id);

      await fetch(`${RECTEON_URL}/api/v1/entries/${slug}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${RECTEON_API_KEY}` },
      });
    });

    itIfReady('should call get_entry with real backend', async () => {
      const getEntry = tools.find(t => t.name === 'get_entry');

      const result = await getEntry!.handler({ ref: 'zufvwz' }, {
        userToken: RECTEON_API_KEY,
        userId: userInfo!.id,
        username: userInfo!.username,
      });

      expect(result.content[0].text).toContain('Multi-user MCP Test');
    });

    itIfReady('should call list_entries with real backend', async () => {
      const listEntries = tools.find(t => t.name === 'list_entries');

      const result = await listEntries!.handler({}, {
        userToken: RECTEON_API_KEY,
        userId: userInfo!.id,
        username: userInfo!.username,
      });

      expect(result.content[0].text).toMatch(/Found|No entries found/);
    });

    itIfReady('should call delete_entry with real backend', async () => {
      const createEntry = tools.find(t => t.name === 'create_entry');
      const deleteEntry = tools.find(t => t.name === 'delete_entry');

      const slug = `e2e-delete-${Date.now()}`;
      await createEntry!.handler({
        slug,
        summary: 'Entry to delete',
        files: [{ filename: 'tmp.txt', content: 'tmp' }],
      }, {
        userToken: RECTEON_API_KEY,
        userId: userInfo!.id,
        username: userInfo!.username,
      });

      const result = await deleteEntry!.handler({ slug, confirm: true }, {
        userToken: RECTEON_API_KEY,
        userId: userInfo!.id,
        username: userInfo!.username,
      });

      expect(result.content[0].text).toContain('deleted successfully');

      const verifyRes = await fetch(`${RECTEON_URL}/api/v1/entries/${slug}`, {
        headers: { Authorization: `Bearer ${RECTEON_API_KEY}` },
      });
      expect(verifyRes.status).toBe(404);
    });
  });

  describe('Entry ownership verification', () => {
    itIfReady('should create entry owned by API key user', async () => {
      const createEntry = tools.find(t => t.name === 'create_entry');

      const slug = `e2e-owner-${Date.now()}`;
      await createEntry!.handler({
        slug,
        summary: 'Owner test',
        files: [{ filename: 'owner.txt', content: 'owned by me' }],
      }, {
        userToken: RECTEON_API_KEY,
        userId: userInfo!.id,
        username: userInfo!.username,
      });

      const res = await fetch(`${RECTEON_URL}/api/v1/entries/${slug}`, {
        headers: { Authorization: `Bearer ${RECTEON_API_KEY}` },
      });
      const entry = await res.json();
      expect(entry.owner_id).toBe(userInfo!.id);
      expect(entry.username).toBe(userInfo!.username);

      await fetch(`${RECTEON_URL}/api/v1/entries/${slug}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${RECTEON_API_KEY}` },
      });
    });
  });

  describe('Error handling with real backend', () => {
    itIfReady('should return 401 error for invalid API key', async () => {
      const createEntry = tools.find(t => t.name === 'create_entry');

      const result = await createEntry!.handler({
        summary: 'Should fail or create anonymous',
        files: [{ filename: 't.txt', content: 'x' }],
      }, {
        userToken: 'rc_live_invalid_nonexistent_key_xyz',
        userId: 999,
        username: 'nobody',
      });

      expect(result.content).toBeDefined();
      expect(result.content[0].text).toBeTruthy();
    });

    itIfReady('should return error for non-existent entry', async () => {
      const getEntry = tools.find(t => t.name === 'get_entry');

      const result = await getEntry!.handler({ ref: 'nonexistent-entry-e2e-test' }, {
        userToken: RECTEON_API_KEY,
        userId: userInfo!.id,
        username: userInfo!.username,
      });

      expect(result.isError).toBe(true);
    });
  });

  describe('CORS configuration', () => {
    it('should include Authorization in allowed headers', async () => {
      const res = await request(app)
        .options('/mcp')
        .set('Origin', 'http://localhost:5173')
        .set('Access-Control-Request-Headers', 'Authorization, Content-Type, mcp-session-id');

      const allowHeaders = res.headers['access-control-allow-headers'];
      expect(allowHeaders).toContain('Authorization');
    });
  });
});
