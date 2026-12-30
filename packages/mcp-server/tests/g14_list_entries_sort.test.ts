import { describe, it, expect, beforeAll, afterAll, afterEach } from 'vitest';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { RecteonClient } from '../src/client.js';
import { listEntriesTool } from '../src/tools/listEntries.js';
import type { SessionContext } from '../src/types.js';

const mockServer = setupServer();

beforeAll(() => mockServer.listen());
afterEach(() => mockServer.resetHandlers());
afterAll(() => mockServer.close());

const client = new RecteonClient({ recteonUrl: 'http://localhost:8080' });

const testContext: SessionContext = {
  userToken: 'rc_live_test_key',
  userId: 1,
  username: 'alice',
};

describe('G14: MCP list_entries sort parity', () => {
  it('passes sort and query parameters through to /api/v1/entries', async () => {
    let capturedUrl: string | undefined;

    mockServer.use(
      http.get('http://localhost:8080/api/v1/entries', ({ request }) => {
        capturedUrl = request.url;
        return HttpResponse.json({
          items: [
            {
              id: 1,
              slug: 'rel-1',
              summary: 'Release 0.5.25 notes',
              tags: ['release'],
              files: [],
              created_at: '2026-01-01T00:00:00Z',
              expires_at: null,
              is_public: true,
            },
          ],
          total: 1,
          page: 1,
          per_page: 20,
        });
      }),
    );

    const tool = listEntriesTool(client);
    const res = await tool.handler({ query: '0.5.25', sort: 'relevance' }, testContext);

    expect(capturedUrl).toBeDefined();
    const url = new URL(capturedUrl!);
    expect(url.searchParams.get('q')).toBe('0.5.25');
    expect(url.searchParams.get('sort')).toBe('relevance');
    expect(res.content[0]?.text ?? '').toContain('Release 0.5.25 notes');
  });

  it('supports oldest and newest sort orders and omits sort when unspecified', async () => {
    const capturedSorts: Array<string | null> = [];

    mockServer.use(
      http.get('http://localhost:8080/api/v1/entries', ({ request }) => {
        const url = new URL(request.url);
        capturedSorts.push(url.searchParams.get('sort'));
        return HttpResponse.json({
          items: [],
          total: 0,
          page: 1,
          per_page: 20,
        });
      }),
    );

    const tool = listEntriesTool(client);
    await tool.handler({ sort: 'oldest' }, testContext);
    await tool.handler({ sort: 'newest' }, testContext);
    await tool.handler({}, testContext);

    expect(capturedSorts).toEqual(['oldest', 'newest', null]);
  });

  it('rejects unsupported sort values cleanly', async () => {
    const tool = listEntriesTool(client);
    const res = await tool.handler({ sort: 'invalid_order' }, testContext);
    expect(res.isError).toBe(true);
  });
});
