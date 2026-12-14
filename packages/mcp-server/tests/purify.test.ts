import { describe, it, expect } from 'vitest';
import { existsSync, readFileSync } from 'fs';
import { dirname, resolve } from 'path';
import { fileURLToPath } from 'url';
import { purifyContent } from '../src/lib/purify.js';

const __dirname = dirname(fileURLToPath(import.meta.url));

// ── 净化共用样例（与 backend/tests/test_purify.py 逐字一致，DEBT0004 契约锚点）──
const MD_WITH_ALT = '![alt text](data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAE=)';
const IMG_NO_ALT = '<img src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAE=">';
const IMG_WITH_ALT = '<img alt="icon" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAE=">';
const UPPERCASE = '![logo](Data:IMAGE/jpeg;base64,QUJDREVGRw==)';
const WS_VARIANT = 'data: image/png;base64,QUJDREVGRw==';
const PLAIN_TEXT = 'plain text with no data:image inside';

const PLACEHOLDER_RE = /\[image:\s*[^\]]*\(\d+(\.\d+)? KB, base64\)\]/;

describe('purifyContent', () => {
  it('BDD-12 markdown base64 替换为占位符并保留 alt', () => {
    const result = purifyContent(MD_WITH_ALT);
    expect(result).toMatch(/\[image:\s*alt text\s*\(\d+(\.\d+)? KB, base64\)\]/);
    expect(result).not.toContain('iVBORw0KGgoAAAANSUhEUgAAAAE=');
  });

  it('BDD-12 <img> 无 alt 替换', () => {
    const result = purifyContent(IMG_NO_ALT);
    expect(result).toMatch(PLACEHOLDER_RE);
    expect(result).not.toContain('iVBORw0KGgoAAAANSUhEUgAAAAE=');
  });

  it('BDD-12 <img alt> 保留 alt', () => {
    const result = purifyContent(IMG_WITH_ALT);
    expect(result).toMatch(/\[image:\s*icon\s*\(\d+(\.\d+)? KB, base64\)\]/);
    expect(result).not.toContain('iVBORw0KGgoAAAANSUhEUgAAAAE=');
  });

  it('BDD-12 大写 Data:IMAGE 替换', () => {
    const result = purifyContent(UPPERCASE);
    expect(result).toMatch(/\[image:\s*logo\s*\(\d+(\.\d+)? KB, base64\)\]/);
    expect(result).not.toContain('QUJDREVGRw==');
  });

  it('BDD-12 空白变体 data: image/ 替换', () => {
    const result = purifyContent(WS_VARIANT);
    expect(result).toMatch(PLACEHOLDER_RE);
    expect(result).not.toContain('QUJDREVGRw==');
  });

  it('BDD-14 无 base64 普通文本原样返回', () => {
    expect(purifyContent(PLAIN_TEXT)).toBe(PLAIN_TEXT);
  });
});

// contract: G3-C6
describe('G3-C6: purifyContent exact parity with backend/recteon/services/purify.py', () => {
  it('matches exact backend placeholder formatting for < 10 KB URIs (2 decimals)', () => {
    // uri = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAE=' (len 50 -> 50*3/4/1024 = 0.0366 -> "0.04")
    expect(purifyContent(MD_WITH_ALT)).toBe('[image: alt text (0.04 KB, base64)]');
    expect(purifyContent(IMG_NO_ALT)).toBe('[image:  (0.04 KB, base64)]');
    expect(purifyContent(IMG_WITH_ALT)).toBe('[image: icon (0.04 KB, base64)]');
    // uri = 'Data:IMAGE/jpeg;base64,QUJDREVGRw==' (len 35 -> 35*3/4/1024 = 0.0256 -> "0.03")
    expect(purifyContent(UPPERCASE)).toBe('[image: logo (0.03 KB, base64)]');
    // uri = 'data: image/png;base64,QUJDREVGRw==' (len 35 -> "0.03")
    expect(purifyContent(WS_VARIANT)).toBe('[image:  (0.03 KB, base64)]');
  });

  it('matches exact backend placeholder formatting for >= 10 KB URIs (0 decimals)', () => {
    // 14,000 chars -> 14000 * 3 / 4 / 1024 = 10.2539 -> "10" (not "10.25")
    const payload = 'A'.repeat(13978);
    const uri = `data:image/png;base64,${payload}`;
    expect(uri.length).toBe(14000);
    expect(purifyContent(`![diagram](${uri})`)).toBe('[image: diagram (10 KB, base64)]');
  });

  it('handles MIME subtypes with +, ., - and whitespace around markdown data URIs', () => {
    const svgMd = '![arch](  data:image/svg+xml;base64,PHN2Zz4=  )';
    expect(purifyContent(svgMd)).toBe('[image: arch (0.02 KB, base64)]');

    const icoRaw = 'icon: data:image/x-icon;base64,AAABAAEAEBAAAA==';
    expect(purifyContent(icoRaw)).toBe('icon: [image:  (0.03 KB, base64)]');
  });

  it('handles unquoted HTML img src and case-insensitive ALT attribute', () => {
    const unquoted = '<IMG class="hero" ALT="banner" SRC=data:image/webp;base64,UklGRh4AAABXRUJQ>';
    expect(purifyContent(unquoted)).toBe('[image: banner (0.03 KB, base64)]');
  });

  it('preserves non-data <img> tags, non-image data URIs, markdown, and code blocks unchanged', () => {
    const doc = [
      '# Architecture Notes',
      '',
      'External image: <img src="https://example.com/pic.png" alt="ext">',
      'Non-image URI: data:text/plain;base64,SGVsbG8=',
      '',
      '```ts',
      'const html = "<script>alert(1)</script><style>body{}</style>";',
      '```',
      '',
      `Embedded: ${MD_WITH_ALT} and ${IMG_WITH_ALT} and ${WS_VARIANT}`,
    ].join('\n');

    const purified = purifyContent(doc);
    expect(purified).toContain('# Architecture Notes');
    expect(purified).toContain('<img src="https://example.com/pic.png" alt="ext">');
    expect(purified).toContain('data:text/plain;base64,SGVsbG8=');
    expect(purified).toContain('const html = "<script>alert(1)</script><style>body{}</style>";');
    expect(purified).toContain(
      'Embedded: [image: alt text (0.04 KB, base64)] and [image: icon (0.04 KB, base64)] and [image:  (0.03 KB, base64)]',
    );
  });

  it('keeps TS regex patterns aligned with backend/recteon/services/purify.py (no silent regex drift)', () => {
    const backendPurifyPath = resolve(__dirname, '../../../backend/recteon/services/purify.py');
    const tsPurifyPath = resolve(__dirname, '../src/lib/purify.ts');
    if (!existsSync(backendPurifyPath)) {
      return;
    }

    const pySrc = readFileSync(backendPurifyPath, 'utf-8');
    const tsSrc = readFileSync(tsPurifyPath, 'utf-8');

    const expectedPatterns: Array<{ name: string; pyLiteral: string; tsLiteral: string }> = [
      {
        name: 'DATA_IMAGE_RE',
        pyLiteral: 'r"data:\\s*image/[a-z0-9.+-]+;base64,[a-z0-9+/=]+"',
        tsLiteral: '/data:\\s*image\\/[a-z0-9.+-]+;base64,[a-z0-9+/=]+/gi',
      },
      {
        name: 'MD_IMAGE_RE',
        pyLiteral: 'r"!\\[([^\\]]*)\\]\\(\\s*(data:\\s*image/[^)\\s]+;base64,[a-z0-9+/=]+)\\s*\\)"',
        tsLiteral: '/!\\[([^\\]]*)\\]\\(\\s*(data:\\s*image\\/[^)\\s]+;base64,[a-z0-9+/=]+)\\s*\\)/gi',
      },
      {
        name: 'IMG_TAG_RE',
        pyLiteral: 'r"<img\\b[^>]*>"',
        tsLiteral: '/<img\\b[^>]*>/gi',
      },
      {
        name: 'IMG_SRC_RE',
        pyLiteral: 'r\'\\bsrc\\s*=\\s*"?(data:\\s*image/[^"\\s>]+;base64,[a-z0-9+/=]+)"?\'',
        tsLiteral: '/\\bsrc\\s*=\\s*"?(data:\\s*image\\/[^"\\s>]+;base64,[a-z0-9+/=]+)"?/i',
      },
      {
        name: 'IMG_ALT_RE',
        pyLiteral: 'r\'\\balt\\s*=\\s*"([^"]*)"\'',
        tsLiteral: '/\\balt\\s*=\\s*"([^"]*)"/i',
      },
    ];

    for (const pattern of expectedPatterns) {
      expect(pySrc, `backend purify.py missing ${pattern.name}`).toContain(pattern.pyLiteral);
      expect(tsSrc, `mcp purify.ts missing ${pattern.name}`).toContain(pattern.tsLiteral);
    }
  });
});
