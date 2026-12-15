import { test, expect } from '@playwright/test'
import fs from 'fs'

/**
 * Debug Server E2E Tests
 * Runs against an isolated debug/E2E backend (never production :8080).
 * All created test entries auto-expire after 1 hour.
 */

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8888'

// Track created test entries
const testEntries: string[] = []

// Helper: Wait for auth initialization with retry
async function waitForAuth(page: any, timeout = 30000) {
  await page
    .locator('button', { hasText: /Sign in|Login/ })
    .or(page.locator('.user-menu-trigger'))
    .first()
    .waitFor({ state: 'visible', timeout })
}

// Helper: Wait for page to be ready (auth state loaded)
async function waitForPageReady(page: any, timeout = 30000) {
  await page.waitForFunction(
    () => {
      const buttons = Array.from(document.querySelectorAll('button'))
      const btnLogin = buttons.some((b) => {
        const text = (b.textContent || '').trim().toLowerCase()
        return text === 'sign in' || text === 'login'
      })
      const userMenu = document.querySelector('.user-menu-trigger')
      return btnLogin || userMenu !== null
    },
    { timeout },
  )
}

// Helper: Setup auth state and wait for initialization
async function setupAuth(page: any, token: string) {
  const url = new URL(BASE_URL)
  await page.context().addCookies([
    {
      name: 'recteon_token',
      value: token,
      domain: url.hostname,
      path: '/',
      httpOnly: true,
      sameSite: 'Lax' as const,
    },
  ])
  await page.goto('/explore')
  await waitForPageReady(page, 30000)
  await waitForAuth(page, 30000)
}

// ========================================
// Production Safety Check
// ========================================

test.beforeAll(async ({ request }) => {
  fs.mkdirSync('/tmp/e2e-results', { recursive: true })

  // CRITICAL: Verify we're NOT connecting to production
  const baseUrl = BASE_URL
  if (
    baseUrl.includes(':8080') ||
    baseUrl.includes('peek.gsis.top') ||
    baseUrl.includes('prod')
  ) {
    throw new Error(
      `FATAL: E2E tests are configured to run against PRODUCTION (${baseUrl}). ` +
        `Tests must only run against an isolated debug/E2E server.`,
    )
  }

  // Verify debug server is running and responding
  try {
    const response = await request.get('/health')
    if (!response.ok()) {
      throw new Error(`Debug server health check failed: ${response.status()}`)
    }
    const health = await response.json()
    console.log(`Connected to debug server version ${health.version}`)
  } catch {
    throw new Error(`FATAL: Cannot connect to debug server at ${baseUrl}.`)
  }
})

test.beforeEach(async ({ context }) => {
  await context.clearCookies()
})

async function createTestEntry(page: any, slug: string, data: any) {
  const response = await page.request.post('/api/v1/entries', {
    data: {
      slug,
      summary: data.summary || 'Test Entry',
      expires_in: '1h',
      files: data.files || [],
      is_public: data.is_public !== undefined ? data.is_public : true,
    },
  })
  if (response.ok()) {
    testEntries.push(slug)
  }
  return response
}

// ========================================
// Test Suite 1: Basic Functionality
// ========================================

test.describe('Debug Server - Basic', () => {
  test('health check', async ({ request }) => {
    const response = await request.get('/health')
    expect(response.status()).toBe(200)
  })

  test('homepage loads', async ({ page }) => {
    await page.goto('/explore')
    await expect(page.locator('body')).toBeVisible()
    await page.screenshot({ path: '/tmp/e2e-results/01-homepage.png' })
  })

  test('create and view code entry', async ({ page }) => {
    const slug = `e2e-code-${Date.now()}`
    const response = await createTestEntry(page, slug, {
      summary: 'E2E Code Test',
      files: [
        {
          filename: 'test.py',
          content: 'def hello():\n    print("Hello World")\n    return 42',
        },
      ],
    })
    expect(response.status()).toBe(201)

    await page.goto(`/${slug}`)
    await page.waitForSelector('.code-body:not(:empty)', { timeout: 30000 })

    const codeText = await page.locator('.code-body').textContent()
    expect(codeText).toContain('def hello')

    await page.screenshot({ path: '/tmp/e2e-results/02-code-viewer.png' })
  })
})

// ========================================
// Test Suite 2: Mermaid
// ========================================

test.describe('Debug Server - Mermaid', () => {
  test('mermaid diagram renders and fills container', async ({ page }) => {
    const slug = `e2e-mermaid-${Date.now()}`
    const response = await createTestEntry(page, slug, {
      summary: 'E2E Mermaid Test',
      files: [
        {
          filename: 'diagram.md',
          content: `# Test

\`\`\`mermaid
graph TD
    A[Start] --> B{Is it?}
    B -->|Yes| C[OK]
    C --> D[Rethink]
    D --> B
    B -->|No| E[End]
\`\`\`
`,
        },
      ],
    })
    expect(response.status()).toBe(201)

    await page.goto(`/${slug}`)
    const svg = page.locator('.diagram-viewer svg').first()
    await expect(svg).toBeVisible({ timeout: 20000 })

    await page.screenshot({ path: '/tmp/e2e-results/03-mermaid-diagram.png', fullPage: true })

    const mermaidCount = await page.locator('.diagram-block').count()
    expect(mermaidCount).toBeGreaterThan(0)

    const box = await svg.boundingBox()
    expect(box?.height).toBeGreaterThan(100)
    expect(box?.width).toBeGreaterThan(200)
  })

  test('mermaid code/diagram toggle preserves chart', async ({ page }) => {
    const slug = `e2e-mermaid-toggle-${Date.now()}`
    const response = await createTestEntry(page, slug, {
      summary: 'E2E Mermaid Toggle Test',
      files: [
        {
          filename: 'diagram.md',
          content: `# Test

\`\`\`mermaid
graph TD
    A[Start] --> B[End]
\`\`\`
`,
        },
      ],
    })
    expect(response.status()).toBe(201)

    await page.goto(`/${slug}`)
    const svg = page.locator('.diagram-viewer svg').first()
    await expect(svg).toBeVisible({ timeout: 20000 })

    // Click Code to switch to code view
    await page.click('.diagram-view-toggle')
    const codeBlock = page.locator('.diagram-code pre').first()
    await expect(codeBlock).toBeVisible({ timeout: 10000 })

    // Click toggle again to switch back to diagram view
    await page.click('.diagram-view-toggle')
    await expect(svg).toBeVisible({ timeout: 15000 })

    const box = await svg.boundingBox()
    expect(box?.height).toBeGreaterThan(100)

    await page.screenshot({ path: '/tmp/e2e-results/04-mermaid-toggle.png' })
  })

  test('mermaid fullscreen fills window', async ({ page }) => {
    const slug = `e2e-mermaid-fs-${Date.now()}`
    const response = await createTestEntry(page, slug, {
      summary: 'E2E Mermaid Fullscreen Test',
      files: [
        {
          filename: 'diagram.md',
          content: `# Test

\`\`\`mermaid
graph TD
    A[Start] --> B[End]
\`\`\`
`,
        },
      ],
    })
    expect(response.status()).toBe(201)

    await page.setViewportSize({ width: 1280, height: 800 })
    await page.goto(`/${slug}`)
    await expect(page.locator('.diagram-viewer svg').first()).toBeVisible({ timeout: 20000 })

    await page.click('[title="Fullscreen"]')

    const modalSvg = page.locator('.diagram-modal svg').first()
    await expect(modalSvg).toBeVisible({ timeout: 10000 })
    const box = await modalSvg.boundingBox()
    expect(box?.width).toBeGreaterThan(800)
    expect(box?.height).toBeGreaterThan(500)

    await page.screenshot({ path: '/tmp/e2e-results/05-mermaid-fullscreen.png' })

    await page.click('.diagram-modal .close-btn')
    await expect(modalSvg).not.toBeVisible()
  })
})

// ========================================
// Test Suite 3: Pagination
// ========================================

test.describe('Debug Server - Pagination', () => {
  test('pagination shows page numbers', async ({ page }) => {
    const ts = Date.now()
    for (let i = 1; i <= 22; i++) {
      await createTestEntry(page, `e2e-page-${ts}-${i}`, {
        summary: `Pagination Test ${i}`,
        files: [{ filename: 'test.txt', content: `Test ${i}` }],
      })
    }

    await page.goto('/explore')
    await page.waitForSelector('.entry-card', { timeout: 10000 })

    const pagination = page.locator('.pagination')
    await expect(pagination).toBeVisible()

    const pageNumbers = await page.locator('.page-num').count()
    expect(pageNumbers).toBeGreaterThan(0)

    await page.screenshot({ path: '/tmp/e2e-results/06-pagination.png' })
  })

  test('page navigation works', async ({ page }) => {
    const ts = Date.now()
    for (let i = 1; i <= 22; i++) {
      await createTestEntry(page, `e2e-pagenav-${ts}-${i}`, {
        summary: `Page Nav Test ${i}`,
        files: [{ filename: 'test.txt', content: `Test ${i}` }],
      })
    }

    await page.goto('/explore')
    await page.waitForSelector('.pagination', { timeout: 10000 })

    const nextPageBtn = page.locator('.page-num:not(.active)').first()
    const [entriesResp] = await Promise.all([
      page.waitForResponse(
        (resp) => resp.url().includes('/api/v1/entries') && resp.request().method() === 'GET',
      ),
      nextPageBtn.click(),
    ])
    expect(entriesResp.ok()).toBeTruthy()
    await expect(page.locator('.entry-card').first()).toBeVisible({ timeout: 10000 })

    const secondPageEntries = await page.locator('.entry-card').count()
    expect(secondPageEntries).toBeGreaterThan(0)

    await page.screenshot({ path: '/tmp/e2e-results/07-page-nav.png' })
  })
})

// ========================================
// Test Suite 4: Theme
// ========================================

test.describe('Debug Server - Theme', () => {
  test('theme toggle works', async ({ page }) => {
    await page.goto('/explore')
    await waitForPageReady(page, 15000)

    const initialTheme = await page.evaluate(() =>
      document.documentElement.getAttribute('data-theme'),
    )

    await page.click('.theme-toggle', { timeout: 10000 })

    await expect
      .poll(() => page.evaluate(() => document.documentElement.getAttribute('data-theme')))
      .not.toBe(initialTheme)

    const newTheme = await page.evaluate(() =>
      document.documentElement.getAttribute('data-theme'),
    )

    await page.screenshot({ path: `/tmp/e2e-results/08-theme-${newTheme}.png` })
  })
})

// ========================================
// Test Suite 5: Mobile
// ========================================

test.describe('Debug Server - Mobile', () => {
  test('mobile layout', async ({ page }) => {
    const response = await page.request.post('/api/v1/entries', {
      data: {
        summary: 'mobile-layout-test',
        expires_in: '1h',
        files: [{ content: 'console.log(1)', filename: 'main.js' }],
      },
    })
    const entry = await response.json()

    await page.setViewportSize({ width: 375, height: 812 })
    await page.goto(`/${entry.slug}`)
    await expect(page.locator('.mobile-bottom-bar')).toBeVisible({ timeout: 15000 })

    await expect(page.locator('.file-sidebar')).not.toBeVisible()
    await expect(page.locator('.toc-sidebar')).not.toBeVisible()

    await page.screenshot({ path: '/tmp/e2e-results/09-mobile.png' })
  })

  test('single file hides Files button on mobile', async ({ page }) => {
    const response = await page.request.post('/api/v1/entries', {
      data: {
        summary: 'mobile-single-file-test',
        expires_in: '1h',
        files: [{ content: 'console.log(1)', filename: 'main.js' }],
      },
    })
    const entry = await response.json()

    await page.setViewportSize({ width: 375, height: 812 })
    await page.goto(`/${entry.slug}`)
    await expect(page.locator('.mobile-bottom-bar')).toBeVisible({ timeout: 15000 })

    await expect(page.locator('[data-testid="mobile-bar-filetree-btn"]')).not.toBeVisible()

    await page.screenshot({ path: '/tmp/e2e-results/10-mobile-single-file.png' })
  })

  test('multi file shows Files button with count on mobile', async ({ page }) => {
    const response = await page.request.post('/api/v1/entries', {
      data: {
        summary: 'mobile-multi-file-test',
        expires_in: '1h',
        files: [
          { content: 'file1', filename: 'a.js' },
          { content: 'file2', filename: 'b.js' },
          { content: 'file3', filename: 'c.js' },
        ],
      },
    })
    const entry = await response.json()

    await page.setViewportSize({ width: 375, height: 812 })
    await page.goto(`/${entry.slug}`)

    const filesButton = page.locator('[data-testid="mobile-bar-filetree-btn"]')
    await expect(filesButton).toBeVisible({ timeout: 15000 })
    await expect(filesButton.locator('.toggle-badge')).toHaveText('3')

    await page.screenshot({ path: '/tmp/e2e-results/11-mobile-multi-file.png' })
  })
})

// ========================================
// Test Suite 6: Authentication
// ========================================

test.describe('Debug Server - Auth', () => {
  test('login button visible when anonymous', async ({ page }) => {
    await page.goto('/explore')
    await waitForPageReady(page, 10000)
    await page
      .locator('button', { hasText: /Sign in|Login/ })
      .first()
      .waitFor({ state: 'visible', timeout: 10000 })
    await expect(page.locator('button', { hasText: /Sign in|Login/ })).toBeVisible()
    await page.screenshot({ path: '/tmp/e2e-results/20-login-button.png' })
  })

  test('login dialog opens and authenticates', async ({ page }) => {
    const uniqueUser = `e2e_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: uniqueUser, password: 'e2epass123' },
    })
    expect(regResp.status()).toBe(201)

    await page.context().clearCookies()

    await page.goto('/explore')
    await waitForPageReady(page, 10000)
    const loginBtn = page.locator('button', { hasText: /Sign in|Login/ }).first()
    await loginBtn.waitFor({ state: 'visible', timeout: 10000 })

    await loginBtn.click()
    await expect(page.locator('.login-dialog')).toBeVisible({ timeout: 10000 })

    await page.fill('#login-username', uniqueUser)
    await page.fill('#login-password', 'e2epass123')

    await page.click('.login__submit')
    await expect(page.locator('.login-dialog')).not.toBeVisible({ timeout: 10000 })
    await expect(page.locator('.user-menu-trigger')).toBeVisible({ timeout: 30000 })

    await page.screenshot({ path: '/tmp/e2e-results/21-login-success.png' })
  })

  test('private entry invisible to anonymous, visible to owner', async ({ page }) => {
    const ts = Date.now()
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: `private_${ts}`, password: 'privpass123' },
    })
    const regData = await regResp.json()
    const token = regData.access_token

    const createResp = await page.request.post('/api/v1/entries', {
      data: {
        summary: 'Private E2E Entry',
        is_public: false,
        expires_in: '1h',
        files: [{ filename: 'secret.py', content: 'SECRET = 42' }],
      },
      headers: { Authorization: `Bearer ${token}` },
    })
    expect(createResp.status()).toBe(201)
    const entry = await createResp.json()

    await page.context().clearCookies()

    const anonList = await page.request.get('/api/v1/entries')
    const anonData = await anonList.json()
    const anonFound = anonData.items.some((i: any) => i.slug === entry.slug)
    expect(anonFound).toBeFalsy()

    const anonDetail = await page.request.get(`/api/v1/entries/${entry.slug}`)
    expect(anonDetail.status()).toBe(404)

    const ownerList = await page.request.get('/api/v1/entries', {
      headers: { Authorization: `Bearer ${token}` },
    })
    const ownerData = await ownerList.json()
    const ownerFound = ownerData.items.some((i: any) => i.slug === entry.slug)
    expect(ownerFound).toBeTruthy()

    await page.screenshot({ path: '/tmp/e2e-results/22-private-visibility.png' })
  })

  test('card shows owner actions for owned entries', async ({ page }) => {
    const ts = Date.now()
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: `card_${ts}`, password: 'cardpass123' },
    })
    const regData = await regResp.json()
    const token = regData.access_token

    await page.request.post('/api/v1/entries', {
      data: {
        summary: 'My Owned Entry',
        expires_in: '1h',
        files: [{ filename: 'hello.py', content: 'print("hi")' }],
      },
      headers: { Authorization: `Bearer ${token}` },
    })

    await setupAuth(page, token)

    const cardActions = page.locator('.card-actions')
    await expect(cardActions.first()).toBeVisible({ timeout: 15000 })

    await page.screenshot({ path: '/tmp/e2e-results/23-owner-card.png' })
  })

  test('visibility toggle works on card', async ({ page }) => {
    const ts = Date.now()
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: `toggle_${ts}`, password: 'togglepass123' },
    })
    const regData = await regResp.json()
    const token = regData.access_token

    const createResp = await page.request.post('/api/v1/entries', {
      data: {
        summary: 'Toggle Test Entry',
        is_public: false,
        expires_in: '1h',
        files: [{ filename: 'code.py', content: 'x = 1' }],
      },
      headers: { Authorization: `Bearer ${token}` },
    })
    expect(createResp.status()).toBe(201)

    await setupAuth(page, token)

    const card = page.locator('.entry-card', { hasText: 'Toggle Test Entry' }).first()
    await expect(card).toBeVisible({ timeout: 15000 })
    await card.hover()

    const toggleBtn = card.locator('[data-testid="visibility-toggle"]')
    await expect(toggleBtn).toBeVisible({ timeout: 15000 })
    await toggleBtn.click()

    const publicItem = page.locator('[data-testid="visibility-item-public"]')
    await expect(publicItem).toBeVisible({ timeout: 10000 })
    await publicItem.click()

    const confirmBtn = page.locator('.confirm-dialog .confirm__btn--primary')
    await expect(confirmBtn).toBeVisible({ timeout: 10000 })
    await confirmBtn.click()

    await expect(page.locator('.toast')).toBeVisible({ timeout: 10000 })

    await page.screenshot({ path: '/tmp/e2e-results/24-visibility-toggle.png' })
  })

  test('logout clears session', async ({ page }) => {
    const ts = Date.now()
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: `logout_${ts}`, password: 'logoutpass123' },
    })
    const regData = await regResp.json()
    const token = regData.access_token

    await setupAuth(page, token)

    await page.click('.user-menu-trigger')
    const logoutBtn = page.locator('.dropdown-item').last()
    await expect(logoutBtn).toBeVisible({ timeout: 10000 })
    await logoutBtn.click()

    await expect(page.locator('button', { hasText: /Sign in|Login/ })).toBeVisible({
      timeout: 10000,
    })

    await expect
      .poll(async () => {
        const cookies = await page.context().cookies()
        return cookies.find((c) => c.name === 'recteon_token')
      })
      .toBeUndefined()

    await page.screenshot({ path: '/tmp/e2e-results/25-logout.png' })
  })
})

// ========================================
// Test Suite 7: All/Mine Tabs
// ========================================

test.describe('Debug Server - All/Mine Tabs', () => {
  test('owner tabs visible when authenticated', async ({ page }) => {
    const ts = Date.now()
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: `tabs_${ts}`, password: 'tabspass123' },
    })
    const regData = await regResp.json()
    const token = regData.access_token

    await setupAuth(page, token)

    await page.waitForFunction(() => document.querySelector('.owner-tabs') !== null, {
      timeout: 30000,
    })

    await expect(page.locator('.owner-tabs')).toBeVisible()
    await expect(page.locator('[data-testid="tab-all"]')).toContainText('All')
    await expect(page.locator('[data-testid="tab-mine"]')).toContainText('Mine')

    await page.screenshot({ path: '/tmp/e2e-results/30-owner-tabs.png' })
  })

  test('Mine tab filters to own entries', async ({ page }) => {
    const ts = Date.now()
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: `mine_${ts}`, password: 'minepass123' },
    })
    const regData = await regResp.json()
    const token = regData.access_token

    await page.request.post('/api/v1/entries', {
      data: {
        summary: 'My Entry',
        expires_in: '1h',
        files: [{ filename: 'mine.py', content: 'x = 1' }],
      },
      headers: { Authorization: `Bearer ${token}` },
    })

    await setupAuth(page, token)

    await Promise.all([
      page.waitForResponse(
        (resp) => resp.url().includes('/api/v1/entries') && resp.request().method() === 'GET',
      ),
      page.click('[data-testid="tab-mine"]'),
    ])
    await page.waitForSelector('.entry-card, .empty-state', { timeout: 10000 })

    const entries = await page.locator('.entry-card').count()
    expect(entries).toBeGreaterThanOrEqual(1)

    await page.screenshot({ path: '/tmp/e2e-results/31-mine-tab.png' })
  })

  test('owner tabs hidden when anonymous', async ({ page }) => {
    await page.goto('/explore')
    await page
      .locator('button', { hasText: /Sign in|Login/ })
      .or(page.locator('.user-menu-trigger'))
      .first()
      .waitFor({ state: 'visible', timeout: 10000 })
    await expect(page.locator('.owner-tabs')).not.toBeVisible()
  })
})

// ========================================
// Test Suite 8: API Key Management
// ========================================

test.describe('Debug Server - API Keys', () => {
  test('Settings link in user menu navigates to API Keys settings', async ({ page }) => {
    const ts = Date.now()
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: `apikey_${ts}`, password: 'apikeypass123' },
    })
    const regData = await regResp.json()
    const token = regData.access_token

    await setupAuth(page, token)

    await page.click('.user-menu-trigger')
    const settingsItem = page.locator('[data-testid="user-menu-settings-item"]')
    await expect(settingsItem).toBeVisible({ timeout: 10000 })
    await expect(settingsItem).toContainText('Settings')
    await settingsItem.click()

    await expect(page.locator('.settings-page')).toBeVisible({ timeout: 30000 })
    const apiKeysTabBtn = page.locator('[data-testid="tab-apikeys"]')
    if (await apiKeysTabBtn.isVisible()) {
      await apiKeysTabBtn.click()
    }
    await expect(page.locator('.apikey-settings-tab:visible')).toBeVisible({ timeout: 15000 })

    await page.screenshot({ path: '/tmp/e2e-results/40-apikey-menu.png' })
  })

  test('API Keys page loads', async ({ page }) => {
    const ts = Date.now()
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: `apikeypage_${ts}`, password: 'apikeypass123' },
    })
    const regData = await regResp.json()
    const token = regData.access_token

    await setupAuth(page, token)
    await page.goto('/settings/apikeys')
    await expect(page.locator('.settings-page')).toBeVisible({ timeout: 30000 })

    const apiKeysTab = page.locator('.apikey-settings-tab:visible')
    await expect(apiKeysTab).toBeVisible({ timeout: 30000 })
    await expect(apiKeysTab.locator('h1')).toContainText('API Keys')

    await page.screenshot({ path: '/tmp/e2e-results/41-apikey-page.png' })
  })

  test('create API key via UI', async ({ page }) => {
    const ts = Date.now()
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: `keycreate_${ts}`, password: 'keypass123' },
    })
    const regData = await regResp.json()
    const token = regData.access_token

    await setupAuth(page, token)
    await page.goto('/settings/apikeys')
    const apiKeysTab = page.locator('.apikey-settings-tab:visible')
    await expect(apiKeysTab).toBeVisible({ timeout: 30000 })

    await apiKeysTab.locator('.page-title-bar .btn-primary').click()
    await expect(page.locator('.dialog')).toBeVisible({ timeout: 10000 })

    await page.fill('#key-name', 'E2E Test Key')
    await page.click('.dialog .btn-primary')

    await expect(page.locator('.key-value')).toBeVisible({ timeout: 15000 })
    await page.screenshot({ path: '/tmp/e2e-results/42-apikey-created.png' })

    await page.click('.dialog .btn-primary')
    await expect(apiKeysTab.locator('.key-card')).toBeVisible({ timeout: 10000 })
    await expect(apiKeysTab.locator('.key-name')).toContainText('E2E Test Key')

    await page.screenshot({ path: '/tmp/e2e-results/43-apikey-list.png' })
  })

  test('API key can create entries', async ({ page }) => {
    const ts = Date.now()
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: `keyentry_${ts}`, password: 'keypass123' },
    })
    const regData = await regResp.json()
    const token = regData.access_token

    const keyResp = await page.request.post('/api/v1/apikeys', {
      data: { name: 'E2E Auto Key' },
      headers: { Authorization: `Bearer ${token}` },
    })
    expect(keyResp.status()).toBe(201)
    const keyData = await keyResp.json()
    const apiKey = keyData.key

    const entryResp = await page.request.post('/api/v1/entries', {
      data: {
        summary: 'Created via API Key',
        expires_in: '1h',
        files: [{ filename: 'auto.py', content: 'result = api_key_works()' }],
      },
      headers: { 'X-API-Key': apiKey },
    })
    expect(entryResp.status()).toBe(201)

    const entry = await entryResp.json()
    expect(entry.owner_id).toBeTruthy()
  })

  test('revoke API key', async ({ page }) => {
    const ts = Date.now()
    const regResp = await page.request.post('/api/v1/auth/register', {
      data: { username: `keyrevoke_${ts}`, password: 'keypass123' },
    })
    const regData = await regResp.json()
    const token = regData.access_token

    await page.request.post('/api/v1/apikeys', {
      data: { name: 'Revoke Me' },
      headers: { Authorization: `Bearer ${token}` },
    })

    await setupAuth(page, token)
    await page.goto('/settings/apikeys')
    const apiKeysTab = page.locator('.apikey-settings-tab:visible')
    await expect(apiKeysTab).toBeVisible({ timeout: 30000 })
    await expect(apiKeysTab.locator('.key-card, .empty-state').first()).toBeVisible({
      timeout: 30000,
    })

    const keyCount = await apiKeysTab.locator('.key-card').count()
    if (keyCount === 0) {
      await page.request.post('/api/v1/apikeys', {
        data: { name: 'Test Key' },
        headers: { Authorization: `Bearer ${token}` },
      })
      await page.reload()
      await expect(apiKeysTab.locator('.key-card').first()).toBeVisible({ timeout: 30000 })
    }

    await apiKeysTab.locator('.btn-danger').first().click()
    await expect(page.locator('.confirm-dialog')).toBeVisible({ timeout: 10000 })

    await page.click('.confirm-dialog .confirm__btn--destructive')
    await expect(apiKeysTab.locator('.key-card')).not.toBeVisible({ timeout: 10000 })

    await page.screenshot({ path: '/tmp/e2e-results/44-apikey-revoked.png' })
  })
})
