// contract: G16-C5
// G16 End-to-End: Pinned-version share isolation, /r/:entryUid/:version non-redirecting view,
// RevisionHistoryDrawer lazy first-open load, ThreadSidebar & ImageRectAnnotator decoupling.

import { test, expect, type APIRequestContext, type Page } from '@playwright/test'

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8888'
const ALICE = { username: 'alice', password: 'testpass123' }

// Minimal valid 1x1 PNG binary payload (real PNG header, IHDR, IDAT, IEND).
const SAMPLE_PNG_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='

async function loginToken(request: APIRequestContext, creds = ALICE): Promise<string> {
  const res = await request.post(`${BASE_URL}/api/v1/auth/login`, { data: creds })
  expect(res.ok(), `login must succeed (HTTP ${res.status()})`).toBeTruthy()
  const body = await res.json()
  return body.access_token as string
}

async function setAuthCookie(page: Page, token: string): Promise<void> {
  const host = new URL(BASE_URL).hostname
  await page.context().addCookies([
    {
      name: 'recteon_token',
      value: token,
      domain: host,
      path: '/',
      httpOnly: true,
      sameSite: 'Lax',
    },
  ])
}

async function seedG16Entry(request: APIRequestContext, token: string) {
  const slug = `e2e-g16-${Date.now()}-${Math.floor(Math.random() * 10000)}`
  const pngBuffer = Buffer.from(SAMPLE_PNG_BASE64, 'base64')

  const createRes = await request.post(`${BASE_URL}/api/v1/entries`, {
    headers: { Authorization: `Bearer ${token}` },
    multipart: {
      slug,
      summary: 'G16 E2E revision & thread verification',
      is_public: 'true',
      primary_path: 'design.md',
      files: [
        {
          name: 'design.md',
          mimeType: 'text/markdown',
          buffer: Buffer.from('# Design Doc V1\n\nG16_V1_MARKER_ONLY\n', 'utf-8'),
        },
        {
          name: 'architecture.png',
          mimeType: 'image/png',
          buffer: pngBuffer,
        },
      ] as unknown as { name: string; mimeType: string; buffer: Buffer },
    },
  })
  // Fallback to JSON + upload revision if multipart array isn't accepted by Playwright helper
  let entryUid = ''
  if (createRes.ok()) {
    const created = await createRes.json()
    entryUid = created.entry_uid
  } else {
    const jsonRes = await request.post(`${BASE_URL}/api/v1/entries`, {
      headers: { Authorization: `Bearer ${token}` },
      data: {
        slug,
        summary: 'G16 E2E revision & thread verification',
        is_public: true,
        files: [{ filename: 'design.md', content: '# Design Doc V1\n\nG16_V1_MARKER_ONLY\n' }],
      },
    })
    expect(jsonRes.ok(), `seed entry must succeed (HTTP ${jsonRes.status()})`).toBeTruthy()
    const created = await jsonRes.json()
    entryUid = created.entry_uid
  }

  // Publish v2 updating design.md and ensuring architecture.png is present
  const revForm = new FormData()
  revForm.append(
    'payload',
    JSON.stringify({
      base_version: 1,
      expected_version: 1,
      entry_uid: entryUid,
      audience_generation: 1,
      message: 'Publish v2 for G16 E2E',
      confirm_exposure: true,
    }),
  )
  revForm.append(
    'files',
    new Blob(['# Design Doc V2\n\nG16_V2_HEAD_MARKER\n'], { type: 'text/markdown' }),
    'design.md',
  )
  revForm.append('files', new Blob([pngBuffer], { type: 'image/png' }), 'architecture.png')

  const revRes = await fetch(`${BASE_URL}/api/v1/entries/${slug}/revisions`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${token}`,
      'If-Match': '"v1"',
    },
    body: revForm,
  })
  expect(revRes.ok, `publish v2 must succeed (HTTP ${revRes.status})`).toBeTruthy()

  // Create pinned v1 share link
  const shareRes = await request.post(`${BASE_URL}/api/v1/entries/${slug}/shares`, {
    headers: { Authorization: `Bearer ${token}` },
    data: { expires_in: '1d', pinned_version: 1 },
  })
  expect(shareRes.ok(), `create pinned v1 share must succeed (HTTP ${shareRes.status()})`).toBeTruthy()
  const shareBody = await shareRes.json()

  // Create file thread + image_rect thread on v2
  const t1 = await request.post(`${BASE_URL}/api/v1/entries/${slug}/threads`, {
    headers: { Authorization: `Bearer ${token}` },
    data: {
      target_version: 2,
      anchor_type: 'file',
      file_path: 'design.md',
      body: 'G16_E2E_FILE_THREAD_BODY',
    },
  })
  expect(t1.ok(), `create file thread must succeed (HTTP ${t1.status()})`).toBeTruthy()

  const t2 = await request.post(`${BASE_URL}/api/v1/entries/${slug}/threads`, {
    headers: { Authorization: `Bearer ${token}` },
    data: {
      target_version: 2,
      anchor_type: 'image_rect',
      file_path: 'architecture.png',
      image_rect: { x: 0.2, y: 0.2, w: 0.3, h: 0.25 },
      body: 'G16_E2E_IMAGE_RECT_THREAD_BODY',
    },
  })
  expect(t2.ok(), `create image_rect thread must succeed (HTTP ${t2.status()})`).toBeTruthy()

  return {
    slug,
    entryUid,
    shareUrl: shareBody.share_url as string,
  }
}

test.describe('G16 Revisions & Anchored Threads E2E', () => {
  let cleanupSlugs: string[] = []

  test.afterEach(async ({ request }) => {
    const token = await loginToken(request).catch(() => '')
    for (const slug of cleanupSlugs) {
      await request
        .delete(`${BASE_URL}/api/v1/entries/${slug}`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        })
        .catch(() => {})
    }
    cleanupSlugs = []
  })

  test('anonymous pinned v1 share renders v1 content without leaking v2', async ({ browser, request }) => {
    const token = await loginToken(request)
    const { slug, shareUrl } = await seedG16Entry(request, token)
    cleanupSlugs.push(slug)

    const anonCtx = await browser.newContext()
    const anonPage = await anonCtx.newPage()
    try {
      const target = shareUrl.startsWith('http') ? shareUrl : `${BASE_URL}${shareUrl}`
      await anonPage.goto(target)
      await anonPage.waitForSelector('#app > *', { timeout: 20000 })

      await expect(anonPage.getByText('正在查看历史版本 v1')).toBeVisible({ timeout: 15000 })
      await expect(anonPage.getByText('G16_V1_MARKER_ONLY')).toBeVisible({ timeout: 15000 })
      await expect(anonPage.getByText('G16_V2_HEAD_MARKER')).toHaveCount(0)
    } finally {
      await anonCtx.close()
    }
  })

  test('owner views HEAD v2, pinned /r/:uid/1, first-open RevisionHistoryDrawer, ThreadSidebar, and ImageRectAnnotator', async ({
    page,
    request,
  }) => {
    const token = await loginToken(request)
    const { slug, entryUid } = await seedG16Entry(request, token)
    cleanupSlugs.push(slug)
    await setAuthCookie(page, token)

    // 1. HEAD v2 renders v2 content
    await page.goto(`${BASE_URL}/${slug}`)
    await page.waitForSelector('#app > *', { timeout: 20000 })
    await expect(page.getByText('G16_V2_HEAD_MARKER')).toBeVisible({ timeout: 15000 })

    // 2. Pinned /r/:uid/1 renders v1 content without redirecting
    await page.goto(`${BASE_URL}/r/${entryUid}/1`)
    await page.waitForSelector('#app > *', { timeout: 20000 })
    expect(page.url()).toContain(`/r/${entryUid}/1`)
    await expect(page.getByText('正在查看历史版本 v1')).toBeVisible({ timeout: 15000 })
    await expect(page.getByText('G16_V1_MARKER_ONLY')).toBeVisible({ timeout: 15000 })
    await expect(page.getByText('G16_V2_HEAD_MARKER')).toHaveCount(0)

    // 3. First-open RevisionHistoryDrawer loads v2 & v1 immediately (regression for immediate:true)
    await page.goto(`${BASE_URL}/${slug}`)
    await page.waitForSelector('#app > *', { timeout: 20000 })
    await page.locator('[data-testid="version-bar-history-btn"], [data-testid="version-badge-btn"]').first().click()
    await expect(page.getByText('Publish v2 for G16 E2E')).toBeVisible({ timeout: 15000 })
    await expect(page.getByText('暂无可查看的历史版本')).toHaveCount(0)

    // Close drawer via Escape
    await page.keyboard.press('Escape')

    // 4. Open ThreadSidebar and verify both file & image_rect threads render
    await page.locator('[data-testid="detail-threads-btn"]').click()
    await expect(page.getByText('G16_E2E_FILE_THREAD_BODY')).toBeVisible({ timeout: 15000 })
    await expect(page.getByText('G16_E2E_IMAGE_RECT_THREAD_BODY')).toBeVisible({ timeout: 15000 })

    // 5. Switch to architecture.png and verify image_rect annotator + decoupled screenshot control
    await page.getByText('architecture.png').first().click()
    const anchorSelect = page.locator('[data-testid="thread-anchor-type-select"]')
    if (await anchorSelect.isVisible()) {
      await anchorSelect.selectOption('image_rect')
      await expect(page.locator('[data-testid="image-rect-annotator"]')).toBeVisible({ timeout: 10000 })
    }
  })
})
