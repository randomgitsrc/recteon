import { test, expect } from '@playwright/test'
import fs from 'fs'

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8888'
const EVIDENCE_DIR = '/tmp/e2e-results/t084'

const LONG_MARKDOWN = Array.from(
  { length: 80 },
  (_, i) => `## Heading ${i + 1}\n\n${`Paragraph ${i + 1} content here. `.repeat(3)}`,
).join('\n\n')

const LONG_CODE = Array.from(
  { length: 200 },
  (_, i) => `// line ${i + 1}: const value_${i} = ${i * 100};`,
).join('\n')

const WIDE_CODE =
  '// This line is very long to test horizontal scrolling: const superLongVariableName = someFunction(argument1, argument2, argument3, argument4, argument5, argument6, argument7, argument8, argument9, argument10, argument11, argument12, argument13, argument14); // end of long line'

const HTML_CONTENT =
  '<!DOCTYPE html><html><body><h1>Test HTML</h1><p>Hello from HTML viewer.</p></body></html>'

const ONE_PX_PNG_B64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='

test.describe('T084 Scroll Architecture', () => {
  test.beforeAll(async ({ request }) => {
    fs.mkdirSync(EVIDENCE_DIR, { recursive: true })

    await request
      .post(`${BASE_URL}/api/v1/entries`, {
        data: {
          summary: 'T084 long markdown',
          slug: 't084-long-markdown',
          is_public: true,
          expires_in: '1h',
          files: [{ filename: 'README.md', content: LONG_MARKDOWN }],
        },
      })
      .catch(() => {})

    await request
      .post(`${BASE_URL}/api/v1/entries`, {
        data: {
          summary: 'T084 long code',
          slug: 't084-long-code',
          is_public: true,
          expires_in: '1h',
          files: [{ filename: 'long.py', content: LONG_CODE }],
        },
      })
      .catch(() => {})

    await request
      .post(`${BASE_URL}/api/v1/entries`, {
        data: {
          summary: 'T084 wide code',
          slug: 't084-wide-code',
          is_public: true,
          expires_in: '1h',
          files: [{ filename: 'wide.js', content: WIDE_CODE }],
        },
      })
      .catch(() => {})

    await request
      .post(`${BASE_URL}/api/v1/entries`, {
        data: {
          summary: 'T084 HTML viewer',
          slug: 't084-html-viewer',
          is_public: true,
          expires_in: '1h',
          files: [{ filename: 'index.html', content: HTML_CONTENT }],
        },
      })
      .catch(() => {})

    await request
      .post(`${BASE_URL}/api/v1/entries`, {
        data: {
          summary: 'T084 image viewer',
          slug: 't084-image-viewer',
          is_public: true,
          expires_in: '1h',
          files: [
            {
              filename: 'test.png',
              content_base64: ONE_PX_PNG_B64,
            },
          ],
        },
      })
      .catch(() => {})
  })

  test.describe('Desktop viewport (1280x800)', () => {
    test.use({ viewport: { width: 1280, height: 800 } })

    test('test_bdd_01_markdown_content_area_scrolls', async ({ page }) => {
      await page.goto(`${BASE_URL}/t084-long-markdown`)
      const contentArea = page.locator('.content-area')
      const markdownViewer = page.locator('.markdown-viewer')
      await expect(markdownViewer).toBeVisible({ timeout: 20000 })

      const initialContentScrollTop = await contentArea.evaluate((el: HTMLElement) => el.scrollTop)

      await contentArea.evaluate((el: HTMLElement) => {
        el.scrollTop = 200
      })

      await expect
        .poll(() => contentArea.evaluate((el: HTMLElement) => el.scrollTop))
        .toBeGreaterThan(initialContentScrollTop)

      const viewerScrollTop = await markdownViewer.evaluate((el: HTMLElement) => el.scrollTop)
      expect(viewerScrollTop).toBe(0)

      await page.screenshot({ path: `${EVIDENCE_DIR}/desktop_1280x800_bdd01.png` })
    })

    test('test_bdd_02_code_content_area_scrolls', async ({ page }) => {
      await page.goto(`${BASE_URL}/t084-long-code`)
      const contentArea = page.locator('.content-area')
      const codeBody = page.locator('.code-body')
      await expect(codeBody).toBeVisible({ timeout: 20000 })

      const initialContentScrollTop = await contentArea.evaluate((el: HTMLElement) => el.scrollTop)

      await contentArea.evaluate((el: HTMLElement) => {
        el.scrollTop = 200
      })

      await expect
        .poll(() => contentArea.evaluate((el: HTMLElement) => el.scrollTop))
        .toBeGreaterThan(initialContentScrollTop)

      const codeScrollTop = await codeBody.evaluate((el: HTMLElement) => el.scrollTop)
      expect(codeScrollTop).toBe(0)

      await page.screenshot({ path: `${EVIDENCE_DIR}/desktop_1280x800_bdd02.png` })
    })

    test('test_bdd_03_code_horizontal_scroll_retained', async ({ page }) => {
      await page.goto(`${BASE_URL}/t084-wide-code`)
      const codePre = page.locator('.code-body pre').first()
      await expect(codePre).toBeVisible({ timeout: 20000 })

      await expect
        .poll(
          () => codePre.evaluate((el: HTMLElement) => el.scrollWidth > el.clientWidth),
          { timeout: 20000 },
        )
        .toBe(true)

      const initialScrollLeft = await codePre.evaluate((el: HTMLElement) => el.scrollLeft)

      await codePre.evaluate((el: HTMLElement) => {
        el.scrollLeft = 100
      })

      await expect
        .poll(() => codePre.evaluate((el: HTMLElement) => el.scrollLeft))
        .toBeGreaterThan(initialScrollLeft)

      await page.screenshot({ path: `${EVIDENCE_DIR}/desktop_1280x800_bdd03.png` })
    })

    test('test_bdd_07_toc_anchor_jump_correct_offset', async ({ page }) => {
      await page.goto(`${BASE_URL}/t084-long-markdown`)
      await expect(page.locator('.markdown-viewer')).toBeVisible({ timeout: 20000 })

      const tocToggle = page.locator('.detail-header button[aria-label="Table of Contents"]')
      const tocLinks = page.locator('.toc-sidebar a')
      if ((await tocLinks.count()) === 0 && (await tocToggle.isVisible())) {
        await tocToggle.click()
      }
      await expect(tocLinks.first()).toBeVisible({ timeout: 10000 })

      const linkCount = await tocLinks.count()
      const targetIndex = linkCount > 5 ? 5 : linkCount - 1
      await tocLinks.nth(targetIndex).click()

      const headingText = (await tocLinks.nth(targetIndex).textContent()) || ''
      const getHeadingOffset = () =>
        page.evaluate((text) => {
          const contentArea = document.querySelector('.content-area') as HTMLElement | null
          if (!contentArea || !text) return -1
          const headings = Array.from(contentArea.querySelectorAll('h1, h2, h3, h4, h5, h6'))
          for (const h of headings) {
            if (h.textContent?.includes(text.trim())) {
              const rect = h.getBoundingClientRect()
              const caRect = contentArea.getBoundingClientRect()
              return Math.round(rect.top - caRect.top)
            }
          }
          return -1
        }, headingText)

      // TocNav uses smooth scrollIntoView with scroll-margin-top: 80px; wait for scroll to settle
      await expect
        .poll(async () => {
          const v = await getHeadingOffset()
          return v >= 0 && v <= 85
        }, { timeout: 5000 })
        .toBe(true)

      const offset = await getHeadingOffset()
      expect(offset).toBeGreaterThanOrEqual(75)
      expect(offset).toBeLessThanOrEqual(85)

      await page.screenshot({ path: `${EVIDENCE_DIR}/desktop_1280x800_bdd07.png` })
    })

    test('test_bdd_09_htmlviewer_iframe_fills_content_area', async ({ page }) => {
      await page.goto(`${BASE_URL}/t084-html-viewer`)

      const iframe = page.locator('.content-area iframe').first()
      await expect(iframe).toBeVisible({ timeout: 20000 })

      const { iframeHeight, expectedHeight } = await page.evaluate(() => {
        const contentArea = document.querySelector('.content-area') as HTMLElement
        const iframeEl = contentArea.querySelector('iframe') as HTMLElement
        const topbar = contentArea.querySelector(
          '[data-testid="sandbox-top-bar"]',
        ) as HTMLElement | null
        const style = getComputedStyle(contentArea)
        const padY = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom)
        const topbarHeight = topbar ? topbar.getBoundingClientRect().height : 0
        return {
          iframeHeight: iframeEl.clientHeight,
          expectedHeight: contentArea.clientHeight - padY - topbarHeight,
        }
      })

      expect(iframeHeight).toBeGreaterThan(0)
      expect(Math.abs(iframeHeight - expectedHeight)).toBeLessThan(5)

      await page.screenshot({ path: `${EVIDENCE_DIR}/desktop_1280x800_bdd09.png` })
    })

    test('test_bdd_10_imageviewer_image_displays_correctly', async ({ page }) => {
      await page.goto(`${BASE_URL}/t084-image-viewer`)

      const img = page.locator('.content-area img').first()
      await expect(img).toBeVisible({ timeout: 20000 })

      const imgBox = await img.boundingBox()
      expect(imgBox).toBeTruthy()
      expect(imgBox!.height).toBeGreaterThan(0)

      const contentAreaBox = await page.locator('.content-area').boundingBox()
      expect(imgBox!.x).toBeGreaterThanOrEqual(contentAreaBox!.x)
      expect(imgBox!.x + imgBox!.width).toBeLessThanOrEqual(
        contentAreaBox!.x + contentAreaBox!.width,
      )

      await page.screenshot({ path: `${EVIDENCE_DIR}/desktop_1280x800_bdd10.png` })
    })
  })

  test.describe('Mobile viewport (390x844)', () => {
    test.use({ viewport: { width: 390, height: 844 } })

    test('test_bdd_08_mobile_markdown_single_padding', async ({ page }) => {
      await page.goto(`${BASE_URL}/t084-long-markdown`)
      const markdownBody = page.locator('.markdown-body')
      await expect(markdownBody).toBeVisible({ timeout: 20000 })

      const markdownBodyPaddingTop = await markdownBody.evaluate(
        (el: HTMLElement) => getComputedStyle(el).paddingTop,
      )

      // MarkdownViewer.vue & markdown.css apply padding: var(--space-4) (16px) on <= 640px viewports
      expect(markdownBodyPaddingTop).toBe('16px')

      await page.screenshot({ path: `${EVIDENCE_DIR}/mobile_390x844_bdd08.png` })
    })
  })
})
