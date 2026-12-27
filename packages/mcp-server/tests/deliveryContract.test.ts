import { describe, it, expect, vi } from 'vitest';
import { getEntryTool } from '../src/tools/getEntry.js';
import type { RecteonClient } from '../src/client.js';

describe('Unified minimal delivery contract in get_entry', () => {
  it('exposes view_url, raw_url, zip_url, per-file download_url and auth boundary for private binary files', async () => {
    const mockClient = {
      getBaseUrl: () => 'http://127.0.0.1:8080',
      fetchEntryRawAuthenticated: vi.fn().mockResolvedValue({
        slug: 'bin-pack',
        summary: 'Synthetic benchmark',
        tags: ['benchmark'],
        team: { slug: 'javis-lab', name: 'javis-lab' },
        teams: [{ slug: 'javis-lab', name: 'javis-lab' }],
        files: [
          {
            id: 101,
            filename: 'index.html',
            path: 'index.html',
            is_binary: false,
            size: 120,
            content: '<html><body>ok</body></html>',
          },
          {
            id: 102,
            filename: 'attachment.bin',
            path: 'attachment.bin',
            is_binary: true,
            size: 131072,
            content: null,
          },
        ],
      }),
      getEntry: vi.fn().mockResolvedValue({
        slug: 'bin-pack',
        is_public: false,
        files: [
          { id: 101, filename: 'index.html', path: 'index.html', is_primary: true },
          { id: 102, filename: 'attachment.bin', path: 'attachment.bin', is_primary: false },
        ],
      }),
    } as unknown as RecteonClient;

    const tool = getEntryTool(mockClient, {
      recteonUrl: 'http://127.0.0.1:8080',
      publicUrl: 'https://hub.recteon.com',
    });

    const result = await tool.handler({ ref: 'bin-pack' }, { userToken: 'rc_live_test' });
    expect(result.isError).toBeUndefined();
    const payload = JSON.parse(result.content[0].text);

    expect(payload.view_url).toBe('https://hub.recteon.com/bin-pack');
    expect(payload.raw_url).toBe('https://hub.recteon.com/api/v1/entries/bin-pack/raw');
    expect(payload.zip_url).toBe('https://hub.recteon.com/api/v1/entries/bin-pack/download');
    expect(payload.primary_file).toBe('index.html');
    expect(payload.visibility).toBe('private');
    expect(payload.auth_required).toBe(true);

    const binFile = payload.files.find((f: { filename: string }) => f.filename === 'attachment.bin');
    expect(binFile.content).toBeNull();
    expect(binFile.download_url).toBe('https://hub.recteon.com/api/v1/entries/bin-pack/files/102/content');
    expect(binFile.download_note).toContain('authorized Bearer credentials');
  });

  it('preserves share token and uses RawFileItem.id for direct per-file download_url without Bearer auth', async () => {
    const mockClient = {
      getBaseUrl: () => 'http://127.0.0.1:8080',
      fetchEntryRaw: vi.fn().mockResolvedValue({
        slug: 'shared-bin',
        summary: 'Shared pack',
        tags: [],
        team: null,
        teams: [],
        files: [
          {
            id: 205,
            filename: 'report.pdf',
            path: 'report.pdf',
            is_binary: true,
            size: 4096,
            content: null,
          },
        ],
      }),
    } as unknown as RecteonClient;

    const tool = getEntryTool(mockClient, {
      recteonUrl: 'http://127.0.0.1:8080',
      publicUrl: 'https://hub.recteon.com',
    });

    const result = await tool.handler(
      { ref: 'https://hub.recteon.com/shared-bin?share=tok_abc' },
      { userToken: 'rc_live_test' },
    );
    const payload = JSON.parse(result.content[0].text);
    expect(payload.auth_required).toBe(false);
    expect(payload.zip_url).toBe('https://hub.recteon.com/api/v1/entries/shared-bin/download?share=tok_abc');
    expect(payload.files[0].download_url).toBe(
      'https://hub.recteon.com/api/v1/entries/shared-bin/files/205/content?share=tok_abc',
    );
  });

  it('falls back to zip_url for binary files on share links only when RawFileItem.id is absent', async () => {
    const mockClient = {
      getBaseUrl: () => 'http://127.0.0.1:8080',
      fetchEntryRaw: vi.fn().mockResolvedValue({
        slug: 'legacy-shared',
        summary: 'Legacy shared pack',
        tags: [],
        team: null,
        teams: [],
        files: [
          {
            filename: 'report.pdf',
            path: 'report.pdf',
            is_binary: true,
            size: 4096,
            content: null,
          },
        ],
      }),
    } as unknown as RecteonClient;

    const tool = getEntryTool(mockClient, {
      recteonUrl: 'http://127.0.0.1:8080',
      publicUrl: 'https://hub.recteon.com',
    });

    const result = await tool.handler(
      { ref: 'https://hub.recteon.com/legacy-shared?share=tok_legacy' },
      { userToken: 'rc_live_test' },
    );
    const payload = JSON.parse(result.content[0].text);
    expect(payload.auth_required).toBe(false);
    expect(payload.files[0].download_url).toBe(
      'https://hub.recteon.com/api/v1/entries/legacy-shared/download?share=tok_legacy',
    );
  });
});
