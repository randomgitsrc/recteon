import { describe, it, expect, beforeAll, afterAll, afterEach } from 'vitest';
import request from 'supertest';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { createExpressApp } from '../src/server.js';
import { RecteonClient } from '../src/client.js';
import { createTools } from '../src/tools/index.js';
import type { ServerConfig } from '../src/types.js';

const mswServer = setupServer();

function makeConfig(overrides: Partial<ServerConfig> = {}): ServerConfig {
  return {
    port: 33333,
    host: '127.0.0.1',
    publicUrl: 'https://mcp.example.com',
    recteonUrl: 'http://localhost:8080',
    apiKey: 'rc_live_mcp_service_caller_key',
    mode: 'remote',
    allowedPaths: [],
    trustAllPaths: false,
    pathNamespaces: {},
    corsOrigins: ['https://chatgpt.com', 'https://gemini.google.com'],
    oauthEnabled: true,
    oauthIssuerUrl: 'https://peek.example.com',
    configSource: 'env',
    configPath: null,
    ...overrides,
  };
}

describe('T009: Multi-user remote MCP OAuth token exchange & caching', () => {
  beforeAll(() => {
    mswServer.listen({ onUnhandledRequest: 'bypass' });
  });

  afterEach(() => {
    mswServer.resetHandlers();
  });

  afterAll(() => {
    mswServer.close();
  });

  it('exchanges distinct inbound tokens for Alice and Bob without passthrough and caches downstream grants', async () => {
    const config = makeConfig();
    const client = new RecteonClient({
      recteonUrl: config.recteonUrl,
      oauthEnabled: true,
      oauthResourceUrl: 'https://mcp.example.com/mcp',
      apiKey: config.apiKey,
    });
    const tools = createTools(client, config);
    const app = createExpressApp(tools, config, client);

    const exchangeCalls: Array<{ subject_token: string; expected_audience?: string; caller: string | null }> = [];
    const seenApiAuthHeaders: string[] = [];

    let aliceRevoked = false;
    mswServer.use(
      http.post('http://localhost:8080/api/v1/auth/oauth/introspect', async ({ request: req }) => {
        const body = (await req.json()) as { token?: string; expected_audience?: string };
        if (body.expected_audience && body.expected_audience !== 'https://mcp.example.com/mcp') {
          return HttpResponse.json({ active: false });
        }
        if (body.token === 'at_alice_inbound' && !aliceRevoked) {
          return HttpResponse.json({ active: true, user_id: 101, username: 'alice', scopes: ['read', 'write'] });
        }
        if (body.token === 'at_bob_inbound') {
          return HttpResponse.json({ active: true, user_id: 202, username: 'bob', scopes: ['read'] });
        }
        return HttpResponse.json({ active: false });
      }),
      http.post('http://localhost:8080/api/v1/auth/oauth/exchange', async ({ request: req }) => {
        const body = (await req.json()) as { subject_token: string; expected_audience?: string };
        exchangeCalls.push({
          subject_token: body.subject_token,
          expected_audience: body.expected_audience,
          caller: req.headers.get('authorization'),
        });
        if (body.expected_audience !== 'https://mcp.example.com/mcp') {
          return HttpResponse.json({ detail: 'bad audience' }, { status: 401 });
        }
        if (body.subject_token === 'at_alice_inbound') {
          return HttpResponse.json({
            access_token: 'at_alice_downstream_api',
            token_type: 'Bearer',
            expires_in: 300,
            user_id: 101,
            username: 'alice',
            scopes: ['read', 'write'],
          });
        }
        if (body.subject_token === 'at_bob_inbound') {
          return HttpResponse.json({
            access_token: 'at_bob_downstream_api',
            token_type: 'Bearer',
            expires_in: 300,
            user_id: 202,
            username: 'bob',
            scopes: ['read'],
          });
        }
        return HttpResponse.json({ detail: 'invalid' }, { status: 401 });
      }),
      http.get('http://localhost:8080/api/v1/entries', ({ request: req }) => {
        const auth = req.headers.get('authorization') || '';
        seenApiAuthHeaders.push(auth);
        const owner = auth === 'Bearer at_alice_downstream_api' ? 'alice-doc' : 'bob-doc';
        return HttpResponse.json({
          items: [
            {
              id: 1,
              slug: owner,
              summary: `Summary for ${owner}`,
              tags: [],
              files: [],
              created_at: '2026-12-01T00:00:00Z',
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

    const listReq = {
      jsonrpc: '2.0',
      id: 1,
      method: 'tools/call',
      params: { name: 'list_entries', arguments: {} },
    };

    const rAlice1 = await request(app)
      .post('/mcp')
      .set('Authorization', 'Bearer at_alice_inbound')
      .set('Accept', 'application/json, text/event-stream')
      .send(listReq);
    expect(rAlice1.status).toBe(200);
    expect(JSON.stringify(rAlice1.body)).toContain('alice-doc');

    const rAlice2 = await request(app)
      .post('/mcp')
      .set('Authorization', 'Bearer at_alice_inbound')
      .set('Accept', 'application/json, text/event-stream')
      .send(listReq);
    expect(rAlice2.status).toBe(200);

    const rBob = await request(app)
      .post('/mcp')
      .set('Authorization', 'Bearer at_bob_inbound')
      .set('Accept', 'application/json, text/event-stream')
      .send(listReq);
    expect(rBob.status).toBe(200);
    expect(JSON.stringify(rBob.body)).toContain('bob-doc');

    const rBad = await request(app)
      .post('/mcp')
      .set('Authorization', 'Bearer at_forged_token')
      .set('Accept', 'application/json, text/event-stream')
      .send(listReq);
    expect(rBad.status).toBe(401);
    expect(rBad.headers['www-authenticate']).toContain('resource_metadata=');
    expect(rBad.headers['www-authenticate']).toContain('error="invalid_token"');

    expect(exchangeCalls).toHaveLength(3);
    expect(exchangeCalls[0]).toEqual({
      subject_token: 'at_alice_inbound',
      expected_audience: 'https://mcp.example.com/mcp',
      caller: 'Bearer rc_live_mcp_service_caller_key',
    });
    expect(seenApiAuthHeaders).toEqual([
      'Bearer at_alice_downstream_api',
      'Bearer at_alice_downstream_api',
      'Bearer at_bob_downstream_api',
    ]);
    expect(seenApiAuthHeaders.join(' ')).not.toContain('at_alice_inbound');
    expect(seenApiAuthHeaders.join(' ')).not.toContain('at_bob_inbound');

    // Grant revocation must immediately invalidate cached exchange (no stale 200 window)
    aliceRevoked = true;
    const rAliceAfterRevoke = await request(app)
      .post('/mcp')
      .set('Authorization', 'Bearer at_alice_inbound')
      .set('Accept', 'application/json, text/event-stream')
      .send(listReq);
    expect(rAliceAfterRevoke.status).toBe(401);
    expect(rAliceAfterRevoke.headers['www-authenticate']).toContain('error="invalid_token"');
  });
});


describe('T010 & T011: PRM /mcp subpath, exact Origin validation, tool securitySchemes & get_profile', () => {
  beforeAll(() => {
    mswServer.listen({ onUnhandledRequest: 'bypass' });
  });

  afterEach(() => {
    mswServer.resetHandlers();
  });

  afterAll(() => {
    mswServer.close();
  });

  it('serves identical RFC 9728 PRM on root and /mcp subpath and enforces exact Origin matching', async () => {
    const config = makeConfig({
      corsOrigins: ['https://chatgpt.com', 'https://gemini.google.com'],
    });
    const client = new RecteonClient({
      recteonUrl: config.recteonUrl,
      oauthEnabled: true,
      oauthResourceUrl: 'https://mcp.example.com/mcp',
      apiKey: config.apiKey,
    });
    const app = createExpressApp(createTools(client, config), config, client);

    const rRoot = await request(app).get('/.well-known/oauth-protected-resource');
    const rSub = await request(app).get('/.well-known/oauth-protected-resource/mcp');
    expect(rRoot.status).toBe(200);
    expect(rSub.status).toBe(200);
    expect(rSub.body).toEqual(rRoot.body);
    expect(rSub.body.resource).toBe('https://mcp.example.com/mcp');
    expect(rSub.body.authorization_servers).toEqual(['https://peek.example.com']);

    // Prefix spoofing Origin must be rejected with 403
    const rSpoof = await request(app)
      .post('/mcp')
      .set('Origin', 'https://chatgpt.com.evil.com')
      .send({ jsonrpc: '2.0', id: 1, method: 'tools/list' });
    expect(rSpoof.status).toBe(403);

    // Exact allowed Origin reaches auth layer (401 with WWW-Authenticate, not 403)
    const rAllowed = await request(app)
      .post('/mcp')
      .set('Origin', 'https://chatgpt.com')
      .send({ jsonrpc: '2.0', id: 1, method: 'tools/list' });
    expect(rAllowed.status).toBe(401);
    expect(rAllowed.headers['www-authenticate']).toContain('resource_metadata=');

    // Dual-origin: mcpPublicUrl overrides publicUrl for PRM resource & WWW-Authenticate
    const dualConfig = makeConfig({
      publicUrl: 'https://peek.example.com',
      mcpPublicUrl: 'https://mcp-custom.example.com',
      oauthIssuerUrl: 'https://peek.example.com',
    });
    const dualApp = createExpressApp(createTools(client, dualConfig), dualConfig, client);
    const dualPrm = await request(dualApp).get('/.well-known/oauth-protected-resource/mcp');
    expect(dualPrm.status).toBe(200);
    expect(dualPrm.body.resource).toBe('https://mcp-custom.example.com/mcp');
    const dual401 = await request(dualApp)
      .post('/mcp')
      .send({ jsonrpc: '2.0', id: 1, method: 'tools/list' });
    expect(dual401.status).toBe(401);
    expect(dual401.headers['www-authenticate']).toContain(
      'resource_metadata="https://mcp-custom.example.com/.well-known/oauth-protected-resource"',
    );
  });

  it('exposes annotations, _meta.securitySchemes, and get_profile with openai/profile marker', async () => {
    const config = makeConfig();
    const client = new RecteonClient({
      recteonUrl: config.recteonUrl,
      oauthEnabled: true,
      oauthResourceUrl: 'https://mcp.example.com/mcp',
      apiKey: config.apiKey,
    });
    const app = createExpressApp(createTools(client, config), config, client);

    mswServer.use(
      http.post('http://localhost:8080/api/v1/auth/oauth/introspect', async () => {
        return HttpResponse.json({
          active: true,
          user_id: 42,
          username: 'alice',
          scopes: ['read'],
        });
      }),
      http.post('http://localhost:8080/api/v1/auth/oauth/exchange', async () => {
        return HttpResponse.json({
          access_token: 'at_alice_downstream_profile',
          token_type: 'Bearer',
          expires_in: 300,
          user_id: 42,
          username: 'alice',
          scopes: ['read'],
        });
      }),
    );

    const listRes = await request(app)
      .post('/mcp')
      .set('Authorization', 'Bearer at_alice_for_profile')
      .set('Accept', 'application/json, text/event-stream')
      .send({ jsonrpc: '2.0', id: 10, method: 'tools/list' });

    expect(listRes.status).toBe(200);
    const listedTools = listRes.body.result.tools as Array<Record<string, unknown>>;
    const profileTool = listedTools.find((t) => t.name === 'get_profile');
    expect(profileTool).toBeDefined();
    expect((profileTool?._meta as Record<string, unknown>)?.['openai/profile']).toBe(true);
    expect((profileTool?._meta as Record<string, unknown>)?.securitySchemes).toEqual([
      { type: 'oauth2', scopes: ['read'] },
    ]);
    expect((profileTool?.annotations as Record<string, unknown>)?.readOnlyHint).toBe(true);

    const deleteTool = listedTools.find((t) => t.name === 'delete_entry');
    expect((deleteTool?.annotations as Record<string, unknown>)?.destructiveHint).toBe(true);
    expect((deleteTool?._meta as Record<string, unknown>)?.securitySchemes).toEqual([
      { type: 'oauth2', scopes: ['delete'] },
    ]);

    const callRes = await request(app)
      .post('/mcp')
      .set('Authorization', 'Bearer at_alice_for_profile')
      .set('Accept', 'application/json, text/event-stream')
      .send({
        jsonrpc: '2.0',
        id: 11,
        method: 'tools/call',
        params: { name: 'get_profile', arguments: {} },
      });

    expect(callRes.status).toBe(200);
    expect(callRes.body.result.isError).toBe(false);
    expect(callRes.body.result.structuredContent).toEqual({
      id: 'rc_user_42',
      name: 'alice',
      nickname: 'alice (Recteon)',
    });
  });
});
