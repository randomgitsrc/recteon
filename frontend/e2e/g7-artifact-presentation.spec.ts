// @contract: G7-C2
// @contract: G7-C4
import { test, expect } from '@playwright/test'
import crypto from 'node:crypto'

const PNG_1X1_B64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAEUlEQVR4nGP4z8DwH4RBCAwBRcwH+conGc8AAAAASUVORK5CYII='

// Minimal valid ZIP file bytes (empty archive EOCD)
const MINIMAL_ZIP_BYTES = Buffer.from([
  0x50, 0x4b, 0x05, 0x06, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
  0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
])

test.describe('G7 Real-Artifact Presentation & Consumption E2E', () => {
  test.describe('Desktop multi-file HTML, ESM/data bridge, sibling nav, source toggle, binary card', () => {
    test.use({ viewport: { width: 1280, height: 800 } })

    test('renders multi-file HTML app inside opaque-origin sandbox with ESM, fetch data, image, sibling nav, and source toggle', async ({
      page,
      request,
    }) => {
      const slug = `g7-html-e2e-${Date.now()}`
      const indexHtml = `<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="./styles/main.css">
</head>
<body>
  <div id="hero" style="background-image: url('./img/pixel.png')">Hero</div>
  <img id="pic" srcset="./img/pixel.png 1x, ./img/pixel.png 2x" alt="pixel">
  <a id="detail-link" href="./detail.html">Open Detail</a>
  <div id="out">loading</div>
  <script type="module" src="./js/app.js"></script>
</body>
</html>`
      const mainCss = `body { background-color: rgb(245, 247, 250); color: rgb(17, 24, 39); }\n`
      const appJs = [
        "import { formatScore } from './util.js';",
        "const res = await fetch('./data/metrics.json');",
        'const payload = await res.json();',
        "document.getElementById('out').textContent = formatScore(payload.score);",
      ].join('\n')
      const utilJs = 'export function formatScore(n) { return `SCORE:${n}`; }\n'
      const metricsJson = JSON.stringify({ score: 99 })
      const detailHtml = '<!doctype html><html><body><h1 id="detail-h1">Detail Page Loaded</h1></body></html>'

      const createResp = await request.post('/api/v1/entries', {
        data: {
          summary: 'G7 Multi-File HTML E2E App',
          slug,
          is_public: true,
          expires_in: '1h',
          files: [
            { path: 'index.html', filename: 'index.html', content: indexHtml },
            { path: 'styles/main.css', filename: 'main.css', content: mainCss },
            { path: 'js/app.js', filename: 'app.js', content: appJs },
            { path: 'js/util.js', filename: 'util.js', content: utilJs },
            { path: 'data/metrics.json', filename: 'metrics.json', content: metricsJson },
            { path: 'img/pixel.png', filename: 'pixel.png', content_base64: PNG_1X1_B64 },
            { path: 'detail.html', filename: 'detail.html', content: detailHtml },
          ],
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

      const frame = page.frameLocator('iframe.html-frame')

      // ES module + transitive import + fetch('./data/metrics.json') executed inside sandbox
      await expect(frame.locator('#out')).toHaveText('SCORE:99', { timeout: 15000 })

      // Image in srcset loaded properly
      await expect
        .poll(() =>
          frame
            .locator('#pic')
            .evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth >= 1),
        )
        .toBe(true)

      // Sibling HTML navigation via postMessage
      await frame.locator('#detail-link').click()
      await expect(frame.locator('#detail-h1')).toHaveText('Detail Page Loaded', {
        timeout: 15000,
      })

      // Toggle HTML source view on and back to preview
      const showSourceBtn = page.getByRole('button', { name: 'Show source code' })
      await expect(showSourceBtn).toBeVisible()
      await showSourceBtn.click()
      await expect(page.locator('.code-viewer')).toBeVisible({ timeout: 10000 })
      const showRenderedBtn = page.getByRole('button', { name: 'Show rendered view' })
      await showRenderedBtn.click()
      await expect(iframeEl).toBeVisible({ timeout: 10000 })
    })

    test('renders BinaryFileCard for non-image binary artifact and downloads byte-exact payload', async ({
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
      const created = await createResp.json()
      const fileId = created.files[0].id

      await page.goto(`/${slug}`)

      const binaryCard = page.locator('[data-testid="binary-file-card"]')
      await expect(binaryCard).toBeVisible({ timeout: 20000 })
      await expect(binaryCard).toContainText('archive.zip')

      // Verify single-file download endpoint delivers exact bytes
      const dlResp = await request.get(`/api/v1/entries/${slug}/files/${fileId}`)
      expect(dlResp.status()).toBe(200)
      const body = await dlResp.body()
      const actualSha = crypto.createHash('sha256').update(body).digest('hex')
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
