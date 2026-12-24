import { describe, it, expect, vi } from 'vitest';
import { createHash } from 'crypto';
import { createEntryTool } from '../src/tools/createEntry.js';
import { getEntryTool } from '../src/tools/getEntry.js';
import type { RecteonClient } from '../src/client.js';
import type { EntryRawResponse, SessionContext } from '../src/types.js';

const sha256 = (text: string): string => createHash('sha256').update(Buffer.from(text, 'utf8')).digest('hex');

const ctx: SessionContext = { userToken: 'test-token' };

describe('e69cs6: MCP create_entry & get_entry multi-file path integrity', () => {
  it('create_entry normalizes subdirectory paths with filename without duplicating full relative paths', async () => {
    const createEntryMock = vi.fn().mockResolvedValue({
      slug: 'abc123',
      summary: 'repro',
      is_public: false,
      created_at: '2026-12-24T00:00:00Z',
      expires_at: null,
      files: [{}, {}, {}, {}],
    });
    const fakeClient = { createEntry: createEntryMock } as unknown as RecteonClient;
    const tool = createEntryTool(fakeClient, 'https://hub.recteon.com');

    await tool.handler(
      {
        summary: 'e68g3x repro',
        files: [
          { filename: 'alpha.txt', path: 'probe', content: 'ALPHA-expected-unique-content\n' },
          { filename: 'beta.txt', path: 'probe', content: 'BETA-second-distinct-payload-longer-than-alpha\n' },
          { filename: 'gamma.txt', path: 'probe/gamma.txt', content: 'GAMMA-already-full-path\n' },
          { filename: 'root-control.txt', content: 'ROOT-control\n', is_primary: true },
        ],
        is_public: false,
      },
      ctx,
    );

    expect(createEntryMock).toHaveBeenCalledTimes(1);
    const sent = createEntryMock.mock.calls[0][0];
    expect(sent.files).toEqual([
      { filename: 'alpha.txt', path: 'probe/alpha.txt', content: 'ALPHA-expected-unique-content\n' },
      { filename: 'beta.txt', path: 'probe/beta.txt', content: 'BETA-second-distinct-payload-longer-than-alpha\n' },
      { filename: 'gamma.txt', path: 'probe/gamma.txt', content: 'GAMMA-already-full-path\n' },
      { filename: 'root-control.txt', path: undefined, content: 'ROOT-control\n', is_primary: true },
    ]);
  });

  it('get_entry resolves canonical full relative paths, same-basename cross-dir files, and legacy dir paths', async () => {
    const alphaContent = 'ALPHA-expected-unique-content\n';
    const betaContent = 'BETA-second-distinct-payload-longer-than-alpha\n';
    const srcIdx = 'export const a = 1;\n';
    const testsIdx = 'export const b = 2;\n';
    const legacyContent = 'LEGACY-dir-path\n';

    const rawResponse: EntryRawResponse = {
      slug: 'e68g3x',
      summary: 'repro',
      tags: [],
      team: null,
      files: [
        { filename: 'alpha.txt', path: 'probe/alpha.txt', is_binary: false, size: alphaContent.length, content: alphaContent },
        { filename: 'beta.txt', path: 'probe/beta.txt', is_binary: false, size: betaContent.length, content: betaContent },
        { filename: 'index.ts', path: 'src/index.ts', is_binary: false, size: srcIdx.length, content: srcIdx },
        { filename: 'index.ts', path: 'tests/index.ts', is_binary: false, size: testsIdx.length, content: testsIdx },
        { filename: 'old.txt', path: 'legacy_dir', is_binary: false, size: legacyContent.length, content: legacyContent },
      ],
    };

    const fakeClient = {
      getBaseUrl: () => 'http://localhost:8080',
      fetchEntryRawAuthenticated: vi.fn().mockResolvedValue(rawResponse),
      getEntry: vi.fn().mockResolvedValue({ origin: null, audit_events: [] }),
    } as unknown as RecteonClient;

    const tool = getEntryTool(fakeClient, {
      recteonUrl: 'http://localhost:8080',
      publicUrl: 'https://hub.recteon.com',
    });

    // 1. Canonical full relative path lookup (must NOT produce probe/alpha.txt/alpha.txt)
    const rAlpha = await tool.handler({ ref: 'e68g3x', file: 'probe/alpha.txt' }, ctx);
    expect(rAlpha.isError).toBeFalsy();
    const alphaParsed = JSON.parse(rAlpha.content[0].text);
    expect(alphaParsed.files).toHaveLength(1);
    expect(sha256(alphaParsed.files[0].content)).toBe(sha256(alphaContent));

    const rBeta = await tool.handler({ ref: 'e68g3x', file: 'probe/beta.txt' }, ctx);
    expect(rBeta.isError).toBeFalsy();
    const betaParsed = JSON.parse(rBeta.content[0].text);
    expect(sha256(betaParsed.files[0].content)).toBe(sha256(betaContent));

    // 2. Same-basename across directories: exact path succeeds, bare basename errors unambiguously
    const rSrc = await tool.handler({ ref: 'e68g3x', file: 'src/index.ts' }, ctx);
    expect(rSrc.isError).toBeFalsy();
    expect(sha256(JSON.parse(rSrc.content[0].text).files[0].content)).toBe(sha256(srcIdx));

    const rTests = await tool.handler({ ref: 'e68g3x', file: 'tests/index.ts' }, ctx);
    expect(rTests.isError).toBeFalsy();
    expect(sha256(JSON.parse(rTests.content[0].text).files[0].content)).toBe(sha256(testsIdx));

    const rAmbig = await tool.handler({ ref: 'e68g3x', file: 'index.ts' }, ctx);
    expect(rAmbig.isError).toBe(true);
    expect(rAmbig.content[0].text).toContain('src/index.ts');
    expect(rAmbig.content[0].text).toContain('tests/index.ts');

    // 3. Legacy pre-fix entry with dir-only path still resolves via dir/filename
    const rLegacy = await tool.handler({ ref: 'e68g3x', file: 'legacy_dir/old.txt' }, ctx);
    expect(rLegacy.isError).toBeFalsy();
    expect(sha256(JSON.parse(rLegacy.content[0].text).files[0].content)).toBe(sha256(legacyContent));
  });
});
