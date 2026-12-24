// @contract: G7-C2
// @contract: G7-C4
import { test, expect } from '@playwright/test'
import crypto from 'node:crypto'
import fs from 'node:fs'
import zlib from 'node:zlib'

const PNG_1X1_B64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAEUlEQVR4nGP4z8DwH4RBCAwBRcwH+conGc8AAAAASUVORK5CYII='

// Oversized binary (> 768 KB) to trigger deterministic server-side binary_too_large skip in /render-report
const OVERSIZED_PNG_BYTES = Buffer.concat([
  Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
  Buffer.alloc(800 * 1024, 0x41),
])

// Minimal valid ZIP file bytes (empty archive EOCD)
const MINIMAL_ZIP_BYTES = Buffer.from([
  0x50, 0x4b, 0x05, 0x06, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
  0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
])

function readZipEntries(zipBuf: Buffer): Map<string, Buffer> {
  // Locate End of Central Directory (0x06054b50)
  let eocd = -1
  for (let i = zipBuf.length - 22; i >= Math.max(0, zipBuf.length - 65557); i--) {
    if (zipBuf.readUInt32LE(i) === 0x06054b50) {
      eocd = i
      break
    }
  }
  if (eocd === -1) throw new Error('Invalid ZIP: missing EOCD')

  const totalEntries = zipBuf.readUInt16LE(eocd + 10)
  const cdOffset = zipBuf.readUInt32LE(eocd + 16)
  const entries = new Map<string, Buffer>()

  let ptr = cdOffset
  for (let n = 0; n < totalEntries; n++) {
    if (zipBuf.readUInt32LE(ptr) !== 0x02014b50) throw new Error('Invalid ZIP central directory')
    const compression = zipBuf.readUInt16LE(ptr + 10)
    const compSize = zipBuf.readUInt32LE(ptr + 20)
    const nameLen = zipBuf.readUInt16LE(ptr + 28)
    const extraLen = zipBuf.readUInt16LE(ptr + 30)
    const commentLen = zipBuf.readUInt16LE(ptr + 32)
    const localHeaderOffset = zipBuf.readUInt32LE(ptr + 42)
    const name = zipBuf.subarray(ptr + 46, ptr + 46 + nameLen).toString('utf-8')
    ptr += 46 + nameLen + extraLen + commentLen

    if (zipBuf.readUInt32LE(localHeaderOffset) !== 0x04034b50) {
      throw new Error(`Invalid ZIP local header for ${name}`)
    }
    const lhNameLen = zipBuf.readUInt16LE(localHeaderOffset + 26)
    const lhExtraLen = zipBuf.readUInt16LE(localHeaderOffset + 28)
    const dataStart = localHeaderOffset + 30 + lhNameLen + lhExtraLen
    const rawData = zipBuf.subarray(dataStart, dataStart + compSize)
    const content = compression === 0 ? rawData : zlib.inflateRawSync(rawData)
    entries.set(name, content)
  }
  return entries
}

test.describe('G7 Real-Artifact Presentation & Consumption E2E', () => {
  test.describe('Desktop multi-dir multi-page HTML, Request fetch bridge, server-trusted diagnostics, and real browser downloads', () => {
    test.use({ viewport: { width: 1280, height: 800 } })

    test('renders multi-dir multi-page HTML without cross-page leakage, supports fetch(new Request), server-trusted render-report, and real ZIP download', async ({
      page,
      request,
    }) => {
      const slug = `g7-html-e2e-${Date.now()}`
      const indexHtml = `<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="./shared/theme.css">
</head>
<body>
  <div id="hero" style="background-image: url('./img/pixel.png')">Hero</div>
  <img id="pic" srcset="./img/pixel.png 1x, ./img/pixel.png 2x" alt="pixel">
  <img id="oversized-img" src="./img/huge.png" alt="oversized">
  <a id="detail-link" href="./pages/detail.html">Open Detail</a>
  <div id="out">loading</div>
  <div id="req-out">loading</div>
  <div id="leak-probe">clean</div>
  <script type="module" src="./js/app.js"></script>
</body>
</html>`

      const detailHtml = `<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="/shared/theme.css">
  <link rel="stylesheet" href="./detail.css">
</head>
<body>
  <h1 id="detail-h1">Detail Page Loaded</h1>
  <div id="detail-script-out">pending</div>
  <script src="./app.js"></script>
</body>
</html>`

      const sharedThemeCss = `body { background-color: rgb(245, 247, 250); color: rgb(17, 24, 39); }\n`
      const detailOnlyCss = `#detail-h1 { color: rgb(185, 28, 28); } #leak-probe { color: rgb(255, 0, 0); }\n`
      const unreferencedCss = `#leak-probe { background-color: rgb(255, 0, 255); }\n`
      const unreferencedJs = `window.__UNREFERENCED_LEAK = true; document.getElementById('leak-probe').textContent = 'LEAKED_UNUSED';\n`

      const rootAppJs = [
        "import { formatScore } from './util.js';",
        "const res1 = await fetch('./data/metrics.json');",
        'const payload1 = await res1.json();',
        "document.getElementById('out').textContent = formatScore(payload1.score);",
        "const res2 = await fetch(new Request('./data/metrics.json'));",
        'const payload2 = await res2.json();',
        "document.getElementById('req-out').textContent = `REQ:${res2.status}:${payload2.score}`;",
        // Attempt to spoof parent inject-report via iframe postMessage (MUST be ignored)
        "window.parent.postMessage({ type: 'recteon:inject-report', report: { version: 1, requested: 99, inlined: 0, skipped: [{ file_id: 999, filename: 'spoofed.js', path: 'spoofed.js', reason: 'not_found', size: 1 }] } }, '*');",
      ].join('\n')

      const utilJs = 'export function formatScore(n) { return `SCORE:${n}`; }\n'
      const detailAppJs = `document.getElementById('detail-script-out').textContent = 'DETAIL_APP_LOADED';\n`
      const metricsJson = JSON.stringify({ score: 99 })

      const files = [
        { path: 'index.html', filename: 'index.html', content: indexHtml },
        { path: 'pages/detail.html', filename: 'detail.html', content: detailHtml },
        { path: 'shared/theme.css', filename: 'theme.css', content: sharedThemeCss },
        { path: 'pages/detail.css', filename: 'detail.css', content: detailOnlyCss },
        { path: 'unreferenced/unused.css', filename: 'unused.css', content: unreferencedCss },
        { path: 'unreferenced/unused.js', filename: 'unused.js', content: unreferencedJs },
        { path: 'js/app.js', filename: 'app.js', content: rootAppJs },
        { path: 'js/util.js', filename: 'util.js', content: utilJs },
        { path: 'pages/app.js', filename: 'app.js', content: detailAppJs },
        { path: 'data/metrics.json', filename: 'metrics.json', content: metricsJson },
        { path: 'img/pixel.png', filename: 'pixel.png', content_base64: PNG_1X1_B64 },
        { path: 'img/huge.png', filename: 'huge.png', content_base64: OVERSIZED_PNG_BYTES.toString('base64') },
      ]

      const createResp = await request.post('/api/v1/entries', {
        data: {
          summary: 'G7 Multi-Dir Multi-Page HTML E2E App',
          slug,
          is_public: true,
          expires_in: '1h',
          files,
        },
      })
      expect(createResp.status()).toBe(201)

      await page.goto(`/${slug}`)

      const iframeEl = page.locator('iframe.html-frame')
      await expect(iframeEl).toBeVisible({ timeout: 20000 })

      // Security invariant: opaque-origin sandbox MUST NOT include allow-same-origin
      const sandboxAttr = await iframeEl.getAttribute('sandbox')
      expect(sandboxAttr).toContain('allow-scripts')
      expect(sandboxAttr).toContain('allow-forms')
      expect(sandboxAttr).not.toContain('allow-same-origin')
      expect(await iframeEl.getAttribute('src')).toContain('inject=auto')

      const frame = page.frameLocator('iframe.html-frame')

      // 1. Both fetch('./data/metrics.json') and fetch(new Request('./data/metrics.json')) return 200 inside sandbox
      await expect(frame.locator('#out')).toHaveText('SCORE:99', { timeout: 15000 })
      await expect(frame.locator('#req-out')).toHaveText('REQ:200:99', { timeout: 15000 })

      // 2. Zero cross-page CSS/JS leakage onto index.html
      await expect(frame.locator('#leak-probe')).toHaveText('clean')
      const leakColors = await frame.locator('#leak-probe').evaluate((el) => {
        const cs = window.getComputedStyle(el)
        return { color: cs.color, bg: cs.backgroundColor }
      })
      expect(leakColors.color).not.toBe('rgb(255, 0, 0)')
      expect(leakColors.bg).not.toBe('rgb(255, 0, 255)')

      // 3. Server-trusted /render-report banner renders real oversized huge.png skip, ignores spoofed iframe postMessage
      const banner = page.locator('[data-testid="inject-report-banner"]')
      await expect(banner).toBeVisible({ timeout: 15000 })
      await expect(banner).toContainText('huge.png')
      await expect(banner).not.toContainText('spoofed.js')

      // 4. Image in srcset loaded properly
      await expect
        .poll(() =>
          frame
            .locator('#pic')
            .evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth >= 1),
        )
        .toBe(true)

      // 5. Real browser click on full ZIP download button -> verify ZIP file count, paths, and SHA-256
      const [zipDownload] = await Promise.all([
        page.waitForEvent('download'),
        page.locator('[data-testid="inject-report-download-btn"]').click(),
      ])
      const zipPath = await zipDownload.path()
      expect(zipPath).toBeTruthy()
      const zipEntries = readZipEntries(fs.readFileSync(zipPath!))
      expect(zipEntries.size).toBe(files.length)
      expect(zipEntries.has('index.html')).toBe(true)
      expect(zipEntries.has('pages/detail.html')).toBe(true)
      expect(zipEntries.has('pages/app.js')).toBe(true)
      expect(zipEntries.has('js/app.js')).toBe(true)
      const expectedHugeSha = crypto.createHash('sha256').update(OVERSIZED_PNG_BYTES).digest('hex')
      const actualHugeSha = crypto.createHash('sha256').update(zipEntries.get('img/huge.png')!).digest('hex')
      expect(actualHugeSha).toBe(expectedHugeSha)

      // 6. Sibling HTML navigation to pages/detail.html -> resolves root-relative /shared/theme.css + ./detail.css + ./app.js (pages/app.js)
      await frame.locator('#detail-link').click()
      await expect(frame.locator('#detail-h1')).toHaveText('Detail Page Loaded', {
        timeout: 15000,
      })
      await expect(frame.locator('#detail-script-out')).toHaveText('DETAIL_APP_LOADED', {
        timeout: 15000,
      })
      const detailColor = await frame
        .locator('#detail-h1')
        .evaluate((el) => window.getComputedStyle(el).color)
      expect(detailColor).toBe('rgb(185, 28, 28)')

      // 7. Toggle HTML source view on and back to preview
      const showSourceBtn = page.getByRole('button', { name: 'Show source code' })
      await expect(showSourceBtn).toBeVisible()
      await showSourceBtn.click()
      await expect(page.locator('.code-viewer')).toBeVisible({ timeout: 10000 })
      const showRenderedBtn = page.getByRole('button', { name: 'Show rendered view' })
      await showRenderedBtn.click()
      await expect(iframeEl).toBeVisible({ timeout: 10000 })
    })

    test('renders BinaryFileCard for non-image binary artifact and real browser click downloads byte-exact payload', async ({
      page,
      request,
    }) => {
      const slug = `g7-bin-e2e-${Date.now()}`
      const expectedSha = crypto.createHash('sha256').update(MINIMAL_ZIP_BYTES).digest('hex')

      const createResp = await request.post('/api/v1/entries', {
        data: {
          summary: 'G7 Binary Artifact E2E',
          slug,
          is_public: true,
          expires_in: '1h',
          files: [
            {
              path: 'archive.zip',
              filename: 'archive.zip',
              content_base64: MINIMAL_ZIP_BYTES.toString('base64'),
            },
          ],
        },
      })
      expect(createResp.status()).toBe(201)

      await page.goto(`/${slug}`)

      const binaryCard = page.locator('[data-testid="binary-file-card"]')
      await expect(binaryCard).toBeVisible({ timeout: 20000 })
      await expect(binaryCard).toContainText('archive.zip')

      // Real browser click on single-file download button -> verify exact SHA-256
      const [fileDownload] = await Promise.all([
        page.waitForEvent('download'),
        page.locator('[data-testid="binary-download-btn"]').click(),
      ])
      const downloadedPath = await fileDownload.path()
      expect(downloadedPath).toBeTruthy()
      const actualSha = crypto
        .createHash('sha256')
        .update(fs.readFileSync(downloadedPath!))
        .digest('hex')
      expect(actualSha).toBe(expectedSha)
    })
  })

  test.describe('Mobile share button accessibility', () => {
    test.use({ viewport: { width: 375, height: 812 } })

    test('mobile detail bar exposes a visible Share button for owner private entry', async ({
      page,
    }) => {
      const uniqueUser = `g7mob_${Date.now()}`
      const regResp = await page.request.post('/api/v1/auth/register', {
        data: { username: uniqueUser, password: 'TestPassword123!' },
      })
      expect(regResp.status()).toBe(201)

      const slug = `g7-mobile-e2e-${Date.now()}`
      const createResp = await page.request.post('/api/v1/entries', {
        data: {
          summary: 'G7 Mobile Share E2E',
          slug,
          is_public: false,
          expires_in: '1h',
          files: [{ filename: 'hello.md', content: '# Mobile Share Test\n\nReady.' }],
        },
      })
      expect(createResp.status()).toBe(201)

      await page.goto(`/${slug}`)
      const shareBtn = page.locator('[data-testid="mobile-bar-share-btn"]')
      await expect(shareBtn).toBeVisible({ timeout: 20000 })
    })
  })
})
