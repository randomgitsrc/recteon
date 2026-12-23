// contract: G3-C7
import { test, expect } from '@playwright/test'

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8888'

const WIDE_CODE_LINE =
  'const recteonKeyboardHorizontalScrollVerificationToken = computeScrollOffset(' +
  Array.from({ length: 24 }, (_, i) => `parameter_${i + 1}`).join(', ') +
  ');'

const LONG_MARKDOWN_WITH_WIDE_PRE = [
  '# Keyboard Scroll Verification Entry',
  '',
  '```typescript',
  WIDE_CODE_LINE,
  '```',
  '',
  ...Array.from(
    { length: 65 },
    (_, i) =>
      `## Section ${i + 1}\n\n` +
      `Paragraph ${i + 1} verifies vertical keyboard navigation inside the primary scroll container. `.repeat(
        3,
      ),
  ),
].join('\n\n')

test.describe('G3-C7 Keyboard Scrolling & Plain-HTTP Auth/Share', () => {
  test.describe('Real keyboard scrolling on long entry', () => {
    test.use({ viewport: { width: 1280, height: 800 } })

    test('vertical keys (PageDown/PageUp/ArrowDown/ArrowUp/Home/End) and horizontal keys (ArrowRight/ArrowLeft) scroll real containers', async ({
      page,
      request,
    }) => {
      const slug = `g3-kbd-scroll-${Date.now()}`
      const createResp = await request.post('/api/v1/entries', {
        data: {
          summary: 'G3-C7 Keyboard Scroll E2E Fixture',
          slug,
          is_public: true,
          expires_in: '1h',
          files: [{ filename: 'README.md', content: LONG_MARKDOWN_WITH_WIDE_PRE }],
        },
      })
      expect(createResp.status()).toBe(201)

      await page.goto(`/${slug}`)

      const contentArea = page.locator('.content-area')
      await expect(contentArea).toBeVisible({ timeout: 20000 })
      await expect(page.locator('.markdown-viewer')).toBeVisible({ timeout: 20000 })

      // Ensure the content area actually overflows vertically
      await expect
        .poll(() =>
          contentArea.evaluate((el: HTMLElement) => el.scrollHeight > el.clientHeight + 200),
        )
        .toBe(true)

      // Ensure focus is on document.body (not inside any input)
      await page.evaluate(() => {
        ;(document.activeElement as HTMLElement | null)?.blur?.()
      })

      const getScrollTop = () => contentArea.evaluate((el: HTMLElement) => el.scrollTop)

      // 1. PageDown increases scrollTop
      const startTop = await getScrollTop()
      expect(startTop).toBe(0)
      await page.keyboard.press('PageDown')
      await expect.poll(getScrollTop).toBeGreaterThan(startTop)
      const afterPageDown = await getScrollTop()

      // 2. ArrowDown increases scrollTop further
      await page.keyboard.press('ArrowDown')
      await expect.poll(getScrollTop).toBeGreaterThan(afterPageDown)
      const afterArrowDown = await getScrollTop()

      // 3. ArrowUp decreases scrollTop
      await page.keyboard.press('ArrowUp')
      await expect.poll(getScrollTop).toBeLessThan(afterArrowDown)
      const afterArrowUp = await getScrollTop()

      // 4. PageUp decreases scrollTop back toward top
      await page.keyboard.press('PageUp')
      await expect.poll(getScrollTop).toBeLessThan(afterArrowUp)

      // 5. End scrolls to the bottom of the container
      await page.keyboard.press('End')
      await expect
        .poll(() =>
          contentArea.evaluate(
            (el: HTMLElement) => el.scrollTop + el.clientHeight >= el.scrollHeight - 10,
          ),
        )
        .toBe(true)

      // 6. Home returns scrollTop to 0
      await page.keyboard.press('Home')
      await expect.poll(getScrollTop).toBe(0)

      // 7. Horizontal ArrowRight / ArrowLeft scrolls the wide <pre> code block
      const pre = contentArea.locator('pre').first()
      await expect(pre).toBeVisible({ timeout: 10000 })

      const isHorizontallyOverflowing = await pre.evaluate(
        (el: HTMLElement) => el.scrollWidth > el.clientWidth,
      )
      expect(isHorizontallyOverflowing).toBe(true)

      const getPreScrollLeft = () => pre.evaluate((el: HTMLElement) => el.scrollLeft)
      expect(await getPreScrollLeft()).toBe(0)

      await page.keyboard.press('ArrowRight')
      await page.keyboard.press('ArrowRight')
      await expect.poll(getPreScrollLeft).toBeGreaterThan(0)
      const afterArrowRight = await getPreScrollLeft()

      await page.keyboard.press('ArrowLeft')
      await expect.poll(getPreScrollLeft).toBeLessThan(afterArrowRight)
    })
  })

  test.describe('Plain-HTTP self-hosted auth & private share flow', () => {
    test('login persists via non-Secure cookie on http://127.0.0.1, private share link loads 200, and logout clears session', async ({
      page,
      browser,
    }) => {
      expect(BASE_URL.startsWith('http://')).toBe(true)

      const uniqueUser = `g3http_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`
      const password = 'g3httppass123'

      // Register user via API, then clear cookies to exercise real UI login over plain HTTP
      const regResp = await page.request.post('/api/v1/auth/register', {
        data: { username: uniqueUser, password },
      })
      expect(regResp.status()).toBe(201)
      await page.context().clearCookies()

      await page.goto('/explore')
      const loginBtn = page.locator('button', { hasText: /Sign in|Login/ }).first()
      await expect(loginBtn).toBeVisible({ timeout: 15000 })

      await loginBtn.click()
      await expect(page.locator('.login-dialog')).toBeVisible({ timeout: 10000 })

      await page.fill('#login-username', uniqueUser)
      await page.fill('#login-password', password)
      await page.click('.login__submit')

      await expect(page.locator('.login-dialog')).not.toBeVisible({ timeout: 10000 })
      await expect(page.locator('.user-menu-trigger')).toBeVisible({ timeout: 15000 })

      // Verify recteon_token cookie is stored without Secure flag on plain HTTP
      const cookiesAfterLogin = await page.context().cookies()
      const authCookie = cookiesAfterLogin.find((c) => c.name === 'recteon_token')
      expect(authCookie).toBeDefined()
      expect(authCookie?.secure).toBe(false)

      // Reload and verify authenticated session persists across full page reload
      await page.reload()
      await expect(page.locator('.user-menu-trigger')).toBeVisible({ timeout: 15000 })

      const meResp = await page.request.get('/api/v1/auth/me')
      expect(meResp.status()).toBe(200)
      const meData = await meResp.json()
      expect(meData.username).toBe(uniqueUser)

      // Create a private entry using the authenticated browser cookie session
      const secretMarker = `PRIVATE_SECRET_${Date.now()}`
      const privateSlug = `g3-private-${Date.now()}`
      const createResp = await page.request.post('/api/v1/entries', {
        data: {
          summary: 'G3-C7 Private Share Entry',
          slug: privateSlug,
          is_public: false,
          expires_in: '1h',
          files: [
            {
              filename: 'secret.md',
              content: `# Confidential\n\nSecret marker: \`${secretMarker}\`\n`,
            },
          ],
        },
      })
      expect(createResp.status()).toBe(201)

      // Create a share link for the private entry
      const shareResp = await page.request.post(`/api/v1/entries/${privateSlug}/shares`, {
        data: { expires_in: '1h' },
      })
      expect(shareResp.status()).toBe(201)
      const shareData = await shareResp.json()
      expect(shareData.share_url).toBeTruthy()

      const shareUrl = shareData.share_url.startsWith('http')
        ? shareData.share_url
        : `${BASE_URL}${shareData.share_url.startsWith('/') ? '' : '/'}${shareData.share_url}`

      // Open share link in a completely fresh unauthenticated context
      const guestContext = await browser.newContext({ baseURL: BASE_URL })
      const guestPage = await guestContext.newPage()
      try {
        // Without share token, private entry must return 404
        const unauthDetail = await guestPage.request.get(`/api/v1/entries/${privateSlug}`)
        expect(unauthDetail.status()).toBe(404)

        // Opening the share link must return 200 and render the private content
        const [entryApiResp] = await Promise.all([
          guestPage.waitForResponse((resp) => {
            if (resp.request().method() !== 'GET') return false
            try {
              return new URL(resp.url()).pathname === `/api/v1/entries/${privateSlug}`
            } catch {
              return false
            }
          }),
          guestPage.goto(shareUrl),
        ])
        expect(entryApiResp.status()).toBe(200)

        await expect(guestPage.locator('.content-area')).toContainText(secretMarker, {
          timeout: 15000,
        })
      } finally {
        await guestContext.close()
      }

      // Logout clears the session and removes recteon_token cookie
      await page.click('.user-menu-trigger')
      const logoutBtn = page.locator('.dropdown-item').last()
      await expect(logoutBtn).toBeVisible({ timeout: 10000 })
      await logoutBtn.click()

      await expect(page.locator('button', { hasText: /Sign in|Login/ }).first()).toBeVisible({
        timeout: 15000,
      })

      await expect
        .poll(async () => {
          const cookies = await page.context().cookies()
          return cookies.find((c) => c.name === 'recteon_token')
        })
        .toBeUndefined()

      const meAfterLogout = await page.request.get('/api/v1/auth/me')
      expect(meAfterLogout.status()).toBe(401)
    })
  })
})
