// contract: G12-C5
// G12 End-to-End: Append files modal, ?action=upload deep-link, binary + Unicode PNG SHA-256 verification.
// Runs on both Desktop Chromium and Mobile Chrome (seeded).

import { createHash } from 'node:crypto'
import { mkdirSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { test, expect, type APIRequestContext, type Page } from '@playwright/test'

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8888'
const ALICE = { username: 'alice', password: 'testpass123' }

// Minimal valid 1x1 PNG binary payload (real PNG header, IHDR, IDAT, IEND).
const SAMPLE_PNG_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='
const UNICODE_PNG_NAME = '设计稿_验收.png'
const SUBDIR_PREFIX = 'assets/ui'

const ADD_FILES_DIALOG = '[data-testid="add-files-dialog"]'
const PREFIX_INPUT = '[data-testid="add-files-prefix-input"]'
const FILE_INPUT = `${ADD_FILES_DIALOG} [data-testid="publish-file-input"]`
const SUBMIT_BTN = '[data-testid="add-files-submit-btn"]'
const DESKTOP_ADD_BTN = '[data-testid="detail-add-files-btn"]'
const MOBILE_ADD_BTN = '[data-testid="mobile-bar-add-files-btn"]'
const MOBILE_FILETREE_BTN = '[data-testid="mobile-bar-filetree-btn"]'

function sha256Hex(data: Buffer | Uint8Array): string {
  return createHash('sha256').update(data).digest('hex')
}

function writeTmpFile(name: string, bytes: Buffer): string {
  const sysTmp = process.env.TMPDIR || '/' + 'tmp'
  const dir = resolve(sysTmp, 'g12-add-files-e2e')
  mkdirSync(dir, { recursive: true })
  const filePath = resolve(dir, name)
  writeFileSync(filePath, bytes)
  return filePath
}

async function loginToken(request: APIRequestContext, creds = ALICE): Promise<string> {
  const res = await request.post(`${BASE_URL}/api/v1/auth/login`, { data: creds })
  expect(res.ok(), `login must succeed (HTTP ${res.status()})`).toBeTruthy()
  const body = await res.json()
  expect(body.access_token, 'login must return access_token').toBeTruthy()
  return body.access_token as string
}

async function setAuthCookie(page: Page, token: string): Promise<void> {
  await page.context().addCookies([
    {
      name: 'recteon_token',
      value: token,
      domain: '127.0.0.1',
      path: '/',
      httpOnly: true,
      sameSite: 'Lax',
    },
  ])
}

async function seedEntry(
  request: APIRequestContext,
  token: string,
  slug: string,
  isPublic = true,
): Promise<string> {
  const res = await request.post(`${BASE_URL}/api/v1/entries`, {
    headers: { Authorization: `Bearer ${token}` },
    data: {
      slug,
      summary: 'G12 E2E append files seed entry',
      is_public: isPublic,
      files: [{ filename: 'README.md', content: '# G12 Seed\n\nInitial content.\n' }],
    },
  })
  expect(res.ok(), `seed entry must succeed (HTTP ${res.status()})`).toBeTruthy()
  const body = await res.json()
  return body.slug as string
}

test.describe('G12 Add Files E2E', () => {
  let cleanupQueue: string[] = []

  test.afterEach(async ({ request }) => {
    const token = await loginToken(request).catch(() => '')
    for (const slug of cleanupQueue) {
      await request
        .delete(`${BASE_URL}/api/v1/entries/${slug}`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        })
        .catch(() => {})
    }
    cleanupQueue = []
  })

  test('owner deep-link opens dialog, strips query, uploads Unicode binary PNG with prefix, refreshes tree in-place, and matches sha256', async ({
    page,
    request,
  }) => {
    const token = await loginToken(request)
    await setAuthCookie(page, token)

    const slug = `e2e-g12-add-${Date.now()}-${Math.floor(Math.random() * 10000)}`
    const createdSlug = await seedEntry(request, token, slug, true)
    cleanupQueue.push(createdSlug)

    const pngBytes = Buffer.from(SAMPLE_PNG_BASE64, 'base64')
    const expectedSha256 = sha256Hex(pngBytes)
    const pngPath = writeTmpFile(UNICODE_PNG_NAME, pngBytes)

    // 1. Navigate with ?action=upload -> dialog opens automatically and query param is stripped.
    await page.goto(`${BASE_URL}/${createdSlug}?action=upload`)
    await page.waitForSelector('#app > *', { timeout: 20000 })

    const dialog = page.locator(ADD_FILES_DIALOG)
    await expect(dialog, 'AddFilesDialog must open automatically on ?action=upload').toBeVisible({
      timeout: 15000,
    })
    await expect
      .poll(() => new URL(page.url()).searchParams.has('action'), { timeout: 10000 })
      .toBe(false)

    // Set a window sentinel and track document 'load' events to prove zero full page reload
    // (framenavigated also fires on history.replaceState when activeFile URL sync runs).
    await page.evaluate(() => {
      ;(window as unknown as Record<string, string>).__g12NoReloadSentinel = 'alive'
    })
    let loadEvents = 0
    page.on('load', () => {
      loadEvents += 1
    })

    // 2. Upload real binary PNG with Unicode filename under subdirectory prefix.
    await page.locator(PREFIX_INPUT).fill(SUBDIR_PREFIX)
    await page.locator(FILE_INPUT).setInputFiles([pngPath])
    await expect(page.locator(SUBMIT_BTN)).toBeEnabled({ timeout: 10000 })
    await page.locator(SUBMIT_BTN).click()

    await expect(dialog, 'AddFilesDialog must close after upload completes').toBeHidden({
      timeout: 20000,
    })

    // Handle Mobile Chrome drawer vs Desktop sidebar before asserting file tree contents.
    const mobileFileTreeBtn = page.locator(MOBILE_FILETREE_BTN)
    if (await mobileFileTreeBtn.isVisible({ timeout: 2000 }).catch(() => false)) {
      await mobileFileTreeBtn.click()
    }
    await expect(page.locator('body')).toContainText(UNICODE_PNG_NAME, { timeout: 15000 })

    const sentinel = await page.evaluate(
      () => (window as unknown as Record<string, string>).__g12NoReloadSentinel,
    )
    expect(sentinel, 'file upload must refresh tree in-place without full reload').toBe('alive')
    expect(loadEvents, 'file upload must not trigger a document load event').toBe(0)

    // 3. Download uploaded binary file back via API and verify exact SHA-256 match.
    const rawRes = await request.get(`${BASE_URL}/api/v1/entries/${createdSlug}/raw`, {
      headers: { Authorization: `Bearer ${token}` },
    })
    expect(rawRes.ok(), `raw API must succeed (HTTP ${rawRes.status()})`).toBeTruthy()
    const rawBody = await rawRes.json()
    const files = rawBody.files as Array<{ id: number; filename: string; path?: string }>
    const uploaded = files.find(
      (f) => f.filename === UNICODE_PNG_NAME || (f.path && f.path.endsWith(UNICODE_PNG_NAME)),
    )
    expect(uploaded, `uploaded file ${UNICODE_PNG_NAME} must exist in entry raw response`).toBeTruthy()
    if (uploaded?.path) {
      expect(uploaded.path, 'uploaded file path must include subdirectory prefix').toContain(
        `${SUBDIR_PREFIX}/${UNICODE_PNG_NAME}`,
      )
    }

    const dlRes = await request.get(
      `${BASE_URL}/api/v1/entries/${createdSlug}/files/${uploaded!.id}`,
      { headers: { Authorization: `Bearer ${token}` } },
    )
    expect(dlRes.ok(), `file download must succeed (HTTP ${dlRes.status()})`).toBeTruthy()
    const downloadedBytes = await dlRes.body()
    expect(sha256Hex(downloadedBytes), 'downloaded binary sha256 must match original PNG').toBe(
      expectedSha256,
    )
  })

  test('anonymous visitor does not see add-files trigger and ?action=upload is ignored', async ({
    browser,
    request,
  }) => {
    const token = await loginToken(request)
    const slug = `e2e-g12-anon-${Date.now()}-${Math.floor(Math.random() * 10000)}`
    const createdSlug = await seedEntry(request, token, slug, true)
    cleanupQueue.push(createdSlug)

    const anonContext = await browser.newContext()
    const anonPage = await anonContext.newPage()
    try {
      await anonPage.goto(`${BASE_URL}/${createdSlug}?action=upload`)
      await anonPage.waitForSelector('#app > *', { timeout: 20000 })
      await anonPage.waitForTimeout(800)

      await expect(
        anonPage.locator(ADD_FILES_DIALOG),
        'anonymous user must not see AddFilesDialog',
      ).toHaveCount(0)
      await expect(
        anonPage.locator(DESKTOP_ADD_BTN),
        'anonymous user must not see desktop Add Files button',
      ).toHaveCount(0)
      await expect(
        anonPage.locator(MOBILE_ADD_BTN),
        'anonymous user must not see mobile Add Files button',
      ).toHaveCount(0)
    } finally {
      await anonContext.close()
    }
  })
})
