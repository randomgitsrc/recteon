// @contract: G7-C1
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import crypto from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { parseEntryRef, isTrustedEntryOrigin } from '../src/lib/entryRef.js';
import { getEntryTool } from '../src/tools/getEntry.js';
import { publishFilesTool } from '../src/tools/publishFiles.js';
import type { RecteonClient } from '../src/client.js';
import type { ServerConfig } from '../src/config.js';
import type { SessionContext } from '../src/types.js';

describe('G7-C1: MCP get_entry trusted-origin auth, share semantics, and cross-instance isolation', () => {
  const internalUrl = 'http://backend:8000';
  const publicUrl = 'https://hub.recteon.com';
  const ctx: SessionContext = { userToken: 'user-secret-token' };

  const sampleRaw = {
    slug: 'priv-doc',
    summary: 'Private Doc',
    tags: [],
    team: { slug: 'javis-lab', name: 'javis-lab' },
    files: [{ filename: 'note.md', path: null, is_binary: false, size: 5, content: 'hello' }],
  };

  function makeMockClient() {
    return {
      getBaseUrl: vi.fn(() => internalUrl),
      fetchEntryRawAuthenticated: vi.fn(async () => sampleRaw),
      fetchEntryRaw: vi.fn(async () => sampleRaw),
      getEntry: vi.fn(async () => ({
        origin: { created_by: { display_label: 'Gemini', agent_key: 'gemini-h' } },
        audit_events: [{ id: 1, action: 'create' }],
      })),
    } as unknown as RecteonClient;
  }

  it('recognizes bare slug, internal recteonUrl, and trusted publicUrl as trusted origins', () => {
    const cfg = { recteonUrl: internalUrl, publicUrl };
    expect(isTrustedEntryOrigin(parseEntryRef('priv-doc', cfg), cfg)).toBe(true);
    expect(isTrustedEntryOrigin(parseEntryRef(`${publicUrl}/priv-doc`, cfg), cfg)).toBe(true);
    expect(isTrustedEntryOrigin(parseEntryRef(`${internalUrl}/priv-doc`, cfg), cfg)).toBe(true);
    expect(isTrustedEntryOrigin(parseEntryRef('https://other-hub.example.com/priv-doc', cfg), cfg)).toBe(false);
  });

  it('authenticates trusted publicUrl and fetches origin/audit via internal client', async () => {
    const client = makeMockClient();
    const tool = getEntryTool(client, { recteonUrl: internalUrl, publicUrl });
    const res = await tool.handler({ ref: `${publicUrl}/priv-doc`, include_audit: true }, ctx);

    expect(res.isError).toBeFalsy();
    expect(client.fetchEntryRawAuthenticated).toHaveBeenCalledWith('priv-doc', 'user-secret-token', {
      metadataOnly: true,
    });
    expect(client.fetchEntryRaw).not.toHaveBeenCalled();
    expect(client.getEntry).toHaveBeenCalledWith('priv-doc', 'user-secret-token', { includeAudit: true });
    const parsed = JSON.parse(res.content[0].text);
    expect(parsed.origin.created_by).toContain('Gemini');
    expect(parsed.audit_events).toHaveLength(1);
  });

  it('authenticates trusted internal recteonUrl even over non-localhost HTTP', async () => {
    const client = makeMockClient();
    const tool = getEntryTool(client, { recteonUrl: internalUrl, publicUrl });
    const res = await tool.handler({ ref: `${internalUrl}/priv-doc` }, ctx);

    expect(res.isError).toBeFalsy();
    expect(client.fetchEntryRawAuthenticated).toHaveBeenCalledWith('priv-doc', 'user-secret-token', {
      metadataOnly: true,
    });
    expect(client.fetchEntryRaw).not.toHaveBeenCalled();
  });

  it('preserves ?share= semantics on trusted publicUrl without forwarding Bearer token', async () => {
    const client = makeMockClient();
    const tool = getEntryTool(client, { recteonUrl: internalUrl, publicUrl });
    const res = await tool.handler({ ref: `${publicUrl}/priv-doc?share=tok_abc123` }, ctx);

    expect(res.isError).toBeFalsy();
    expect(client.fetchEntryRawAuthenticated).not.toHaveBeenCalled();
    expect(client.fetchEntryRaw).toHaveBeenCalledWith(internalUrl, 'priv-doc', {
      shareToken: 'tok_abc123',
      metadataOnly: true,
    });
  });

  it('never forwards credentials to third-party Recteon instances (cross-instance isolation)', async () => {
    const client = makeMockClient();
    const tool = getEntryTool(client, { recteonUrl: internalUrl, publicUrl });
    const res = await tool.handler({ ref: 'https://third-party.example.org/ext-slug' }, ctx);

    expect(res.isError).toBeFalsy();
    expect(client.fetchEntryRawAuthenticated).not.toHaveBeenCalled();
    expect(client.getEntry).not.toHaveBeenCalled();
    expect(client.fetchEntryRaw).toHaveBeenCalledWith('https://third-party.example.org', 'ext-slug', {
      shareToken: undefined,
      metadataOnly: true,
    });
  });
});

describe('G7-C1: Local MCP publish_files strict byte fidelity (GBK, late-NUL binary, CRLF)', () => {
  let tmpDir: string;

  beforeEach(async () => {
    tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), 'recteon-g7-pf-'));
  });

  afterEach(async () => {
    await fs.rm(tmpDir, { recursive: true, force: true });
  });

  it('uploads GBK text (no NUL), late-NUL binary (>8KB), and CRLF UTF-8 with exact SHA-256', async () => {
    // 1. GBK-encoded Chinese text ("中文测试") without any NUL byte
    const gbkBytes = Buffer.from([0xd6, 0xd0, 0xce, 0xc4, 0xb2, 0xe2, 0xca, 0xd4]);
    // 2. Binary with NUL byte only at offset 12,000 (> 8000 bytes)
    const lateNulBytes = Buffer.concat([
      Buffer.alloc(12000, 0x41),
      Buffer.from([0x00, 0x01, 0x02, 0xff]),
    ]);
    // 3. UTF-8 text with CRLF line endings
    const crlfBytes = Buffer.from('line1\r\nline2\r\nline3\r\n', 'utf-8');

    const gbkPath = path.join(tmpDir, 'gbk.txt');
    const lateNulPath = path.join(tmpDir, 'late-nul.bin');
    const crlfPath = path.join(tmpDir, 'crlf.txt');
    await fs.writeFile(gbkPath, gbkBytes);
    await fs.writeFile(lateNulPath, lateNulBytes);
    await fs.writeFile(crlfPath, crlfBytes);

    let capturedFiles: Array<{ filename: string; content?: string; content_base64?: string }> = [];
    const mockClient = {
      getBaseUrl: () => 'http://localhost:8080',
      createEntry: vi.fn(async (req: { files: typeof capturedFiles }) => {
        capturedFiles = req.files;
        return {
          id: 1,
          slug: 'g7-test',
          summary: 'G7 Test',
          view_url: 'http://localhost:8080/g7-test',
          is_public: false,
          files: [],
        };
      }),
    } as unknown as RecteonClient;

    const config = {
      mode: 'local',
      recteonUrl: 'http://localhost:8080',
      allowedPaths: [tmpDir],
      trustAllPaths: false,
    } as unknown as ServerConfig;

    const tool = publishFilesTool(mockClient, config);
    const res = await tool.handler(
      { paths: [gbkPath, lateNulPath, crlfPath], summary: 'G7 Byte Fidelity' },
      { userToken: 'tok' },
    );

    expect(res.isError).toBeFalsy();
    expect(capturedFiles).toHaveLength(3);

    const byName = new Map(capturedFiles.map((f) => [f.filename, f]));
    const sha = (b: Buffer) => crypto.createHash('sha256').update(b).digest('hex');

    // GBK must be sent as exact base64, NOT corrupted via UTF-8 decode
    const gbkSent = byName.get('gbk.txt')!;
    expect(gbkSent.content_base64).toBeDefined();
    expect(gbkSent.content).toBeUndefined();
    expect(sha(Buffer.from(gbkSent.content_base64!, 'base64'))).toBe(sha(gbkBytes));

    // Late-NUL binary must be sent as exact base64
    const lateSent = byName.get('late-nul.bin')!;
    expect(lateSent.content_base64).toBeDefined();
    expect(lateSent.content).toBeUndefined();
    expect(sha(Buffer.from(lateSent.content_base64!, 'base64'))).toBe(sha(lateNulBytes));

    // CRLF UTF-8 must preserve exact \r\n bytes
    const crlfSent = byName.get('crlf.txt')!;
    expect(crlfSent.content).toBe('line1\r\nline2\r\nline3\r\n');
    expect(sha(Buffer.from(crlfSent.content!, 'utf-8'))).toBe(sha(crlfBytes));
  });
});
