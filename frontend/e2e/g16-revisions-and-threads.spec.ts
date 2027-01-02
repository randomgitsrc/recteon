// contract: G16-C5
// G16 End-to-End: Pinned-version share isolation, /r/:entryUid/:version non-redirecting view,
// RevisionHistoryDrawer lazy first-open load, bidirectional Viewer <-> ThreadSidebar focus loop,
// ShareDialog pinned-version creation, and least-privilege read_comment API Key enforcement.

import { test, expect, type APIRequestContext, type Page } from '@playwright/test'

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8888'
const ALICE = { username: 'alice', password: 'testpass123' }

// Minimal valid 1x1 PNG binary payload (real PNG header, IHDR, IDAT, IEND).
const SAMPLE_PNG_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='

const SAMPLE_PY_V2 = [
  'def compute_score(items):',
  '    total = 0',
  '    for item in items:',
  '        total += item.weight',
  '    return total',
].join('\n')

async function loginToken(request: APIRequestContext, creds = ALICE): Promise<string> {
  let res = await request.post(`${BASE_URL}/api/v1/auth/login`, { data: creds })
  if (res.status() === 401) {
    await request.post(`${BASE_URL}/api/v1/auth/register`, {
      data: { username: creds.username, password: creds.password, email: `${creds.username}@example.com` },
    }).catch(() => {})
    res = await request.post(`${BASE_URL}/api/v1/auth/login`, { data: creds })
  }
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

  const createForm = new FormData()
  createForm.append('slug', slug)
  createForm.append('summary', 'G16 E2E revision & thread verification')
  createForm.append('is_public', 'false')
  createForm.append('primary_path', 'design.md')
  createForm.append(
    'files',
    new Blob(['# Design Doc V1\n\nG16_V1_MARKER_ONLY\n'], { type: 'text/markdown' }),
    'design.md',
  )
  createForm.append('files', new Blob([pngBuffer], { type: 'image/png' }), 'architecture.png')

  const createRes = await fetch(`${BASE_URL}/api/v1/entries`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}` },
    body: createForm,
  })
  expect(createRes.ok, `seed entry must succeed (HTTP ${createRes.status})`).toBeTruthy()
  const created = (await createRes.json()) as { entry_uid?: string }
  let entryUid = created.entry_uid || ''
  if (!entryUid) {
    const metaRes = await request.get(`${BASE_URL}/api/v1/entries/${slug}`, {
      headers: { Authorization: `Bearer ${token}` },
    })
    expect(metaRes.ok(), `fetch entry metadata must succeed (HTTP ${metaRes.status()})`).toBeTruthy()
    const meta = await metaRes.json()
    entryUid = meta.entry_uid as string
  }
  expect(entryUid, 'entry_uid must be resolved').toBeTruthy()

  // Publish v2 updating design.md, adding app.py, and ensuring architecture.png is present
  const revForm = new FormData()
  revForm.append(
    'manifest',
    JSON.stringify({
      base_version: 1,
      expected_version: 1,
      entry_uid: entryUid,
      audience_generation: 1,
      change_summary: 'Publish v2 for G16 E2E',
      confirm_exposure: true,
    }),
  )
  revForm.append(
    'files',
    new Blob(['# Design Doc V2\n\nG16_V2_HEAD_MARKER\n'], { type: 'text/markdown' }),
    'design.md',
  )
  revForm.append('files', new Blob([SAMPLE_PY_V2], { type: 'text/x-python' }), 'app.py')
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
      anchor: { x: 0.2, y: 0.2, w: 0.3, h: 0.25 },
      body: 'G16_E2E_IMAGE_RECT_THREAD_BODY',
    },
  })
  expect(t2.ok(), `create image_rect thread must succeed (HTTP ${t2.status()})`).toBeTruthy()
  const t2Body = await t2.json()

  return {
    slug,
    entryUid,
    shareUrl: shareBody.share_url as string,
    imageThreadId: (t2Body.thread?.id ?? t2Body.id) as number,
  }
}

test.describe('G16 Revisions & Anchored Threads E2E', () => {
  let cleanupSlugs: string[] = []
  let cleanupKeyIds: number[] = []

  test.afterEach(async ({ request }) => {
    const token = await loginToken(request).catch(() => '')
    for (const slug of cleanupSlugs) {
      await request
        .delete(`${BASE_URL}/api/v1/entries/${slug}`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        })
        .catch(() => {})
    }
    for (const keyId of cleanupKeyIds) {
      await request
        .delete(`${BASE_URL}/api/v1/api-keys/${keyId}`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        })
        .catch(() => {})
    }
    cleanupSlugs = []
    cleanupKeyIds = []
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
    await page.getByText('design.md').first().click()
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
    await page.locator('[data-testid="version-switcher-btn"]').click()
    await page.locator('[data-testid="open-revision-history-btn"]').click()
    await expect(page.getByText('Publish v2 for G16 E2E')).toBeVisible({ timeout: 15000 })
    await expect(page.getByText('暂无可查看的历史版本')).toHaveCount(0)

    // Close drawer via close button
    await page.locator('button[aria-label="Close revision history"]').click()
    await expect(page.locator('[data-testid="revision-history-backdrop"]')).toBeHidden({ timeout: 5000 })

    // 4. Open ThreadSidebar and verify both file & image_rect threads render with plain Chinese labels
    await page.locator('[data-testid="toggle-threads-btn"]').click()
    await expect(page.getByText('G16_E2E_FILE_THREAD_BODY')).toBeVisible({ timeout: 15000 })
    await expect(page.getByText('G16_E2E_IMAGE_RECT_THREAD_BODY')).toBeVisible({ timeout: 15000 })
    await expect(page.locator('.anchor-badge', { hasText: '图片框选' }).first()).toBeVisible()

    // 5. Switch to architecture.png and open composer -> select image_rect -> verify annotator mounts
    await page.getByText('architecture.png').first().click()
    await page.locator('[data-testid="new-thread-btn"]').click()
    const anchorSelect = page.locator('[data-testid="anchor-type-select"]')
    await expect(anchorSelect).toBeVisible({ timeout: 10000 })
    await anchorSelect.selectOption('image_rect')
    await expect(page.locator('[data-testid="image-rect-annotator"]')).toBeVisible({ timeout: 10000 })
  })

  test('bidirectional Viewer <-> Threads loop: line-range creation from CodeViewer and focus jump for code & image_rect', async ({
    page,
    request,
  }) => {
    const token = await loginToken(request)
    const { slug, imageThreadId } = await seedG16Entry(request, token)
    cleanupSlugs.push(slug)
    await setAuthCookie(page, token)

    await page.goto(`${BASE_URL}/${slug}`)
    await page.waitForSelector('#app > *', { timeout: 20000 })

    // 1. Switch to app.py and click line 2 then Shift-click line 4 in CodeViewer
    await page.getByText('app.py').first().click()
    const lineNumbers = page.locator('.line-number')
    await expect(lineNumbers.nth(3)).toBeVisible({ timeout: 15000 })
    await lineNumbers.nth(1).click()
    await lineNumbers.nth(3).click({ modifiers: ['Shift'] })

    // 2. ThreadSidebar & ThreadComposer auto-open prefilled with line_range 2..4 and collapsed attachment drawer
    await expect(page.locator('[data-testid="thread-composer"]')).toBeVisible({ timeout: 10000 })
    await expect(page.locator('[data-testid="anchor-type-select"]')).toHaveValue('text_line_range')
    await expect(page.locator('[data-testid="anchor-start-line"]')).toHaveValue('2')
    await expect(page.locator('[data-testid="anchor-end-line"]')).toHaveValue('4')
    await expect(page.locator('.composer-attachment-drawer')).not.toHaveAttribute('open', '')

    // 3. Submit the line-range thread
    await page.locator('[data-testid="thread-body-input"]').fill('G16_E2E_LINE_RANGE_LOOP')
    await page.locator('[data-testid="composer-submit-btn"]').click()

    const lineThreadCard = page.locator('[data-testid^="thread-card-"]', {
      hasText: 'G16_E2E_LINE_RANGE_LOOP',
    })
    await expect(lineThreadCard).toBeVisible({ timeout: 15000 })
    await expect(lineThreadCard.locator('.anchor-badge')).toContainText('代码行')

    // 4. Switch away to design.md, then click "定位" on the line-range thread -> jumps back to app.py & highlights lines 2..4
    await page.getByText('design.md').first().click()
    await expect(page.getByText('G16_V2_HEAD_MARKER')).toBeVisible({ timeout: 10000 })

    await lineThreadCard.locator('[data-testid^="focus-thread-"]').click()
    await expect(page.locator('.line.line-highlighted')).toHaveCount(3, { timeout: 15000 })

    // 5. Click "定位" on the seeded image_rect thread -> switches to architecture.png & renders image-rect-highlight
    await page.locator(`[data-testid="focus-thread-${imageThreadId}"]`).click()
    await expect(page.locator('[data-testid="image-viewer"]')).toBeVisible({ timeout: 15000 })
    await expect(page.locator('[data-testid="image-rect-highlight"]')).toBeVisible({ timeout: 15000 })
  })

  test('ShareDialog on historical /r/:uid/1 defaults to pinned v1 and creates an isolated share link', async ({
    browser,
    page,
    request,
  }) => {
    const token = await loginToken(request)
    const { slug, entryUid } = await seedG16Entry(request, token)
    cleanupSlugs.push(slug)
    await setAuthCookie(page, token)

    // Open historical v1 view
    await page.goto(`${BASE_URL}/r/${entryUid}/1`)
    await page.waitForSelector('#app > *', { timeout: 20000 })
    await expect(page.getByText('正在查看历史版本 v1')).toBeVisible({ timeout: 15000 })

    // Open ShareDialog and switch to create view
    await page.locator('.share-btn[aria-label="Share"]').first().click()
    const newLinkBtn = page.locator('.create-new-link-btn, .create-share-btn').first()
    await expect(newLinkBtn).toBeVisible({ timeout: 10000 })
    await newLinkBtn.click()

    // On historical view, pinned v1 mode must be active by default
    const pinnedBtn = page.locator('[data-testid="share-version-pinned"]')
    await expect(pinnedBtn).toBeVisible({ timeout: 10000 })
    await expect(pinnedBtn).toHaveAttribute('aria-checked', 'true')

    // Create the pinned share link and verify Pinned v1 badge appears
    await page.locator('.create-link-btn').click()
    const newRow = page.locator('.share-link-row.new-link')
    await expect(newRow).toBeVisible({ timeout: 15000 })
    await expect(newRow.locator('[data-testid^="share-pinned-badge-"]')).toContainText('Pinned v1')

    const createdUrl = await newRow.locator('.link-url-container').getAttribute('title')
    expect(createdUrl, 'created share URL must be present').toBeTruthy()

    // Open the newly UI-created share URL in a clean anonymous context and verify v1 isolation
    const anonCtx = await browser.newContext()
    const anonPage = await anonCtx.newPage()
    try {
      const target = createdUrl!.startsWith('http') ? createdUrl! : `${BASE_URL}${createdUrl}`
      await anonPage.goto(target)
      await anonPage.waitForSelector('#app > *', { timeout: 20000 })
      await expect(anonPage.getByText('G16_V1_MARKER_ONLY')).toBeVisible({ timeout: 15000 })
      await expect(anonPage.getByText('G16_V2_HEAD_MARKER')).toHaveCount(0)
    } finally {
      await anonCtx.close()
    }
  })

  test('ApiKeySettingsTab read_comment preset issues a comment-only key enforced by backend', async ({
    page,
    request,
  }) => {
    const token = await loginToken(request)
    const { slug, entryUid } = await seedG16Entry(request, token)
    cleanupSlugs.push(slug)
    await setAuthCookie(page, token)

    // Navigate to API Keys settings tab
    await page.goto(`${BASE_URL}/settings/apikeys`)
    await expect(page.locator('[data-testid="apikeys-content"]').first()).toBeVisible({ timeout: 15000 })

    // Open Create Key modal and choose read_comment preset
    await page.getByRole('button', { name: 'Create Key' }).first().click()
    const keyName = `g16-review-agent-${Date.now()}`
    await page.locator('#key-name').fill(keyName)
    await page.locator('[data-testid="apikey-scope-preset"]').selectOption('read_comment')
    await page.getByRole('button', { name: 'Create', exact: true }).click()

    // Capture the newly issued plaintext key
    const keyValueEl = page.locator('.key-value')
    await expect(keyValueEl).toBeVisible({ timeout: 15000 })
    const issuedKey = (await keyValueEl.textContent())?.trim() || ''
    expect(issuedKey).toMatch(/^rc_live_/)

    await page.getByRole('button', { name: "I've Saved It" }).click()

    // Verify the key card displays the read + comment scope badge
    const keyCard = page.locator('[data-testid^="api-key-"]', { hasText: keyName })
    await expect(keyCard).toBeVisible({ timeout: 15000 })
    await expect(keyCard.locator('[data-testid^="api-key-scopes-"]')).toContainText('read + comment')

    // Track key ID for cleanup
    const cardTestId = await keyCard.getAttribute('data-testid')
    const idMatch = cardTestId?.match(/^api-key-(\d+)$/)
    if (idMatch) cleanupKeyIds.push(Number(idMatch[1]))

    // Live enforcement check 1: read_comment key CAN post a thread comment (201)
    const commentRes = await request.post(`${BASE_URL}/api/v1/entries/${slug}/threads`, {
      headers: { Authorization: `Bearer ${issuedKey}` },
      data: {
        target_version: 2,
        anchor_type: 'entry',
        body: 'G16_E2E_READ_COMMENT_KEY_ALLOWED',
      },
    })
    expect(commentRes.status(), 'read_comment key must be allowed to post threads').toBe(201)

    // Live enforcement check 2: read_comment key CANNOT publish a new revision (403)
    const writeForm = new FormData()
    writeForm.append(
      'payload',
      JSON.stringify({
        base_version: 2,
        expected_version: 2,
        entry_uid: entryUid,
        audience_generation: 1,
        message: 'Should be blocked by read_comment scope',
      }),
    )
    const writeRes = await fetch(`${BASE_URL}/api/v1/entries/${slug}/revisions`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${issuedKey}`,
        'If-Match': '"v2"',
      },
      body: writeForm,
    })
    expect(writeRes.status, 'read_comment key must be denied write access (403)').toBe(403)
  })
})
