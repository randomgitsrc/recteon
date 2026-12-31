// TPV0107 统一访问认证与 MCP 授权体系 —— 前端与端到端浏览器验证（BDD-40–BDD-45）
//
// 运行：E2E_SPEC=e2e/tpv0107-auth-oauth.spec.ts make debug-test
// 前置：debug backend :8888 在线（已启用 OAuth 且已跑 make debug-seed）；严禁触碰 :8080。
//
// 环境隔离：[PROD_NOT_TOUCHED]
//   - 全部请求走 BASE_URL（默认 http://127.0.0.1:8888 debug backend）。
//   - 所有临时创建的 OAuth client / grant / entry 均创建即注册，并在 afterEach 无条件清理
//     （接受 200/204/404 为已清理），不污染 debug DB。
//
// 视口与作用域约定（P2-design.md §4.3 / §6 #8 / ## UI 设计）：
//   - 桌面 1280×800 使用 `.desktop-only` 作用域定位 Settings 域元素
//   - 移动 390×844（及 Pixel 5 393×727 / 下限 360px）使用 `.mobile-only` 作用域定位
//   - 截图落盘 frontend/test-results/evidence/
//     - desktop_1280x800.png
//     - mobile_390x844.png

import { test, expect, request as pwRequest, type Page, type APIRequestContext } from '@playwright/test'
import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8888'
const EVIDENCE_DIR = path.resolve(
  fileURLToPath(new URL('.', import.meta.url)),
  'test-results/evidence',
)

const ALICE_USER = 'alice'
const ALICE_PASS = 'testpass123'
const CALLBACK_URI = 'http://127.0.0.1:8889/callback'

interface CleanupQueue {
  clientIds: string[]
  grantIds: string[]
  slugs: string[]
}

const cleanupQueue: CleanupQueue = {
  clientIds: [],
  grantIds: [],
  slugs: [],
}

/** Clear the module-scoped cleanup queue without rebinding it. */
function resetCleanupQueue(): void {
  cleanupQueue.clientIds.length = 0
  cleanupQueue.grantIds.length = 0
  cleanupQueue.slugs.length = 0
}

/** Unique per test invocation (parallel projects can share the same millisecond). */
function uniqueSuffix(): string {
  return `${Date.now()}-${crypto.randomBytes(4).toString('hex')}`
}

function makePkcePair(): { verifier: string; challenge: string } {
  const verifier = crypto.randomBytes(32).toString('base64url')
  const challenge = crypto.createHash('sha256').update(verifier).digest('base64url')
  return { verifier, challenge }
}

function buildAuthorizeUrl(params: {
  clientId: string
  redirectUri?: string
  scope?: string
  state?: string
  challenge?: string
}): string {
  const sp = new URLSearchParams({
    response_type: 'code',
    client_id: params.clientId,
    redirect_uri: params.redirectUri ?? CALLBACK_URI,
    scope: params.scope ?? 'read write',
    state: params.state ?? `st-${Date.now()}`,
    code_challenge: params.challenge ?? makePkcePair().challenge,
    code_challenge_method: 'S256',
  })
  return `${BASE_URL}/oauth/authorize?${sp.toString()}`
}

async function loginApiAsAlice(ctx: APIRequestContext): Promise<string> {
  const res = await ctx.post(`${BASE_URL}/api/v1/auth/login`, {
    data: { username: ALICE_USER, password: ALICE_PASS },
  })
  expect(res.ok(), `alice 登录失败: HTTP ${res.status()}`).toBeTruthy()
  const body = await res.json()
  return body.access_token as string
}

async function loginBrowserAsAlice(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/explore`)
  await page.locator('.explore-actions').waitFor({ state: 'visible', timeout: 15000 }).catch(() => undefined)

  const signInBtn = page.locator('.explore-actions button:has-text("Sign in")')
  const loginBtn = page.locator('.explore-actions button:has-text("Login")')
  const btn = (await signInBtn.count()) > 0 ? signInBtn : loginBtn

  if (await btn.isVisible().catch(() => false)) {
    await btn.click()
    await page.locator('.login-dialog').waitFor({ state: 'visible', timeout: 10000 })
    await page.locator('#login-username').fill(ALICE_USER)
    await page.locator('#login-password').fill(ALICE_PASS)
    await page.locator('.login__submit').click()
    await expect(page.locator('.login-dialog')).not.toBeVisible({ timeout: 15000 })
    await expect(page.locator('.explore-actions button:has-text("Sign in")')).toHaveCount(0, { timeout: 15000 })
    await page.waitForURL('**/explore', { timeout: 15000 })
  }
}

async function createEphemeralClient(
  adminToken: string,
  clientId: string,
  clientName: string,
): Promise<void> {
  const ctx = await pwRequest.newContext({ baseURL: BASE_URL })
  try {
    const res = await ctx.post('/api/v1/admin/oauth/clients', {
      headers: { Authorization: `Bearer ${adminToken}` },
      data: {
        client_id: clientId,
        client_name: clientName,
        redirect_uris: [CALLBACK_URI],
        grant_types: ['authorization_code', 'refresh_token'],
        token_endpoint_auth_method: 'none',
        scope: 'read write share delete',
      },
    })
    expect([200, 201]).toContain(res.status())
    cleanupQueue.clientIds.push(clientId)
  } finally {
    await ctx.dispose()
  }
}

async function listGrantsViaApi(token: string): Promise<Array<{ grant_id: string; client_id: string; client_name: string; scopes: string[]; created_at: string }>> {
  const ctx = await pwRequest.newContext({ baseURL: BASE_URL })
  try {
    const res = await ctx.get('/api/v1/auth/oauth/grants', {
      headers: { Authorization: `Bearer ${token}` },
    })
    expect(res.status()).toBe(200)
    const body = await res.json()
    // The API responds `{ items: [...] }` (see docs/architecture/authz-model.md);
    // `grants` is tolerated for older shapes.
    return Array.isArray(body) ? body : (body.items ?? body.grants ?? [])
  } finally {
    await ctx.dispose()
  }
}

async function completeConsentInBrowser(
  page: Page,
  clientId: string,
  scope = 'read write',
): Promise<{ code: string; verifier: string }> {
  const { verifier, challenge } = makePkcePair()
  const state = `st-${clientId}-${Date.now()}`

  await page.route(`${CALLBACK_URI}*`, async (route) => {
    await route.fulfill({ status: 200, contentType: 'text/plain', body: 'oauth-callback-ok' })
  })

  await page.goto(
    buildAuthorizeUrl({
      clientId,
      scope,
      state,
      challenge,
    }),
  )

  const root = page.locator('[data-testid="oauth-consent-page"]')
  await expect(root).toHaveAttribute('data-consent-state', /^(ready|already-granted)$/, { timeout: 15000 })

  await page.locator('[data-testid="oauth-consent-approve"]').click()
  await page.waitForURL(`${CALLBACK_URI}*`, { timeout: 15000 })

  const callbackUrl = new URL(page.url())
  const code = callbackUrl.searchParams.get('code')
  expect(code, '授权同意后回调 URL 必须包含 code').toBeTruthy()
  return { code: code!, verifier }
}

async function exchangeCodeForToken(clientId: string, code: string, verifier: string): Promise<string> {
  const ctx = await pwRequest.newContext({ baseURL: BASE_URL })
  try {
    const res = await ctx.post('/oauth/token', {
      form: {
        grant_type: 'authorization_code',
        client_id: clientId,
        code,
        redirect_uri: CALLBACK_URI,
        code_verifier: verifier,
      },
    })
    expect(res.status(), `token exchange 应返回 200，实得 ${res.status()}`).toBe(200)
    const body = await res.json()
    expect(body.access_token).toBeTruthy()
    return body.access_token as string
  } finally {
    await ctx.dispose()
  }
}

async function runCleanup(): Promise<void> {
  const ctx = await pwRequest.newContext({ baseURL: BASE_URL })
  try {
    const loginRes = await ctx.post('/api/v1/auth/login', {
      data: { username: ALICE_USER, password: ALICE_PASS },
    }).catch(() => null)
    const token = loginRes && loginRes.ok() ? ((await loginRes.json()).access_token as string) : ''
    const headers = token ? { Authorization: `Bearer ${token}` } : {}

    while (cleanupQueue.grantIds.length > 0) {
      const gid = cleanupQueue.grantIds.pop()!
      const del = await ctx.delete(`/api/v1/auth/oauth/grants/${gid}`, { headers }).catch(() => null)
      if (del) expect([200, 204, 404]).toContain(del.status())
    }
    while (cleanupQueue.clientIds.length > 0) {
      const cid = cleanupQueue.clientIds.pop()!
      const del = await ctx.delete(`/api/v1/admin/oauth/clients/${cid}`, { headers }).catch(() => null)
      if (del) expect([200, 204, 404]).toContain(del.status())
    }
    while (cleanupQueue.slugs.length > 0) {
      const slug = cleanupQueue.slugs.pop()!
      const del = await ctx.delete(`/api/v1/entries/${slug}`, { headers }).catch(() => null)
      if (del) expect([200, 204, 404]).toContain(del.status())
    }
  } finally {
    await ctx.dispose()
  }
}

test.describe.configure({ mode: 'serial' })

test.beforeAll(async ({ request }) => {
  if (BASE_URL.includes(':8080') || BASE_URL.includes('prod')) {
    throw new Error(`FATAL: E2E tests must NOT run against production (${BASE_URL})`)
  }
  const resp = await request.get(`${BASE_URL}/health`)
  expect(resp.ok(), `debug backend 健康检查失败: ${resp.status()}`).toBeTruthy()
  fs.mkdirSync(EVIDENCE_DIR, { recursive: true })
})

test.beforeEach(async ({ context }) => {
  await context.clearCookies()
  // The queue is module-scoped, and the two Playwright projects (chromium /
  // Mobile Chrome) run in the same worker sequentially. Without resetting it,
  // a sibling project's afterEach would revoke clients that this test created
  // but has not finished using (observed as grants revoked ~0.3s after creation).
  resetCleanupQueue()
})

test.afterEach(async () => {
  await runCleanup()
})

// ============================================================================
// 桌面 1280×800
// ============================================================================
test.describe('TPV0107 desktop 1280x800', () => {
  test.use({ viewport: { width: 1280, height: 800 } })

  test('test_bdd_40_authorized_apps_list_and_revoke', async ({ page, request }) => {
    const adminToken = await loginApiAsAlice(request)
    const cid1 = `e2e-app-1-${uniqueSuffix()}`
    const cid2 = `e2e-app-2-${uniqueSuffix()}`
    await createEphemeralClient(adminToken, cid1, 'E2E App One')
    await createEphemeralClient(adminToken, cid2, 'E2E App Two')

    await loginBrowserAsAlice(page)
    const auth1 = await completeConsentInBrowser(page, cid1, 'read write')
    const token1 = await exchangeCodeForToken(cid1, auth1.code, auth1.verifier)
    const auth2 = await completeConsentInBrowser(page, cid2, 'read')
    const token2 = await exchangeCodeForToken(cid2, auth2.code, auth2.verifier)

    const grants = await listGrantsViaApi(adminToken)
    for (const g of grants) {
      if (g.client_id === cid1 || g.client_id === cid2) {
        cleanupQueue.grantIds.push(g.grant_id)
      }
    }
    const g1 = grants.find((g) => g.client_id === cid1)
    const g2 = grants.find((g) => g.client_id === cid2)
    expect(g1).toBeTruthy()
    expect(g2).toBeTruthy()

    await page.goto(`${BASE_URL}/settings?tab=authorized-apps`)
    const container = page.locator('.desktop-only [data-testid="authorized-apps-content"]')
    await expect(container).toBeVisible({ timeout: 15000 })

    const row1 = page.locator(`.desktop-only [data-testid="authorized-app-${g1!.grant_id}"]`)
    const row2 = page.locator(`.desktop-only [data-testid="authorized-app-${g2!.grant_id}"]`)
    await expect(row1).toBeVisible()
    await expect(row2).toBeVisible()
    await expect(page.locator(`.desktop-only [data-testid="authorized-app-${g1!.grant_id}-name"]`)).toContainText('E2E App One')
    await expect(page.locator(`.desktop-only [data-testid="authorized-app-${g1!.grant_id}-scope"]`)).toContainText('read')
    await expect(page.locator(`.desktop-only [data-testid="authorized-app-${g1!.grant_id}-created"]`)).toBeVisible()

    // 撤销第 1 条应用
    await page.locator(`.desktop-only [data-testid="revoke-grant-${g1!.grant_id}"]`).click()
    await page.locator('.confirm-dialog .confirm__btn--destructive').click()

    await expect(row1).toHaveCount(0, { timeout: 10000 })
    await expect(row2).toBeVisible()

    // 原 token 访问被拒，第 2 条仍可访问
    const anonCtx = await pwRequest.newContext({ baseURL: BASE_URL })
    try {
      const revokedRes = await anonCtx.get('/api/v1/entries', {
        headers: { Authorization: `Bearer ${token1}` },
      })
      expect([401, 403]).toContain(revokedRes.status())

      const activeRes = await anonCtx.get('/api/v1/entries', {
        headers: { Authorization: `Bearer ${token2}` },
      })
      expect(activeRes.status()).toBe(200)
    } finally {
      await anonCtx.dispose()
    }
  })

  test('test_bdd_41_desktop_authorized_apps_reachable_and_no_overflow', async ({ page, request }) => {
    const adminToken = await loginApiAsAlice(request)
    const cid = `e2e-desk-41-${uniqueSuffix()}`
    await createEphemeralClient(adminToken, cid, 'Desktop Viewport App')

    await loginBrowserAsAlice(page)
    await completeConsentInBrowser(page, cid, 'read write')

    const grants = await listGrantsViaApi(adminToken)
    const target = grants.find((g) => g.client_id === cid)
    expect(target).toBeTruthy()
    cleanupQueue.grantIds.push(target!.grant_id)

    await page.goto(`${BASE_URL}/settings`)
    const tabBtn = page.locator('.desktop-only [data-testid="tab-authorized-apps"]')
    await expect(tabBtn).toBeVisible({ timeout: 15000 })
    await tabBtn.click()

    const container = page.locator('.desktop-only [data-testid="authorized-apps-content"]')
    await expect(container).toBeVisible({ timeout: 10000 })

    const metrics = await page.evaluate(() => {
      const el = document.querySelector('.desktop-only [data-testid="authorized-apps-content"]') as HTMLElement | null
      return {
        docOverflow: document.documentElement.scrollWidth <= document.documentElement.clientWidth,
        elOverflow: !!el && el.scrollWidth <= el.clientWidth,
      }
    })
    expect(metrics.docOverflow).toBe(true)
    expect(metrics.elOverflow).toBe(true)

    // Screenshot the target region (not just the viewport top) so the evidence
    // actually shows the authorized-apps content being asserted above.
    await container.scrollIntoViewIfNeeded()
    await page.screenshot({ path: `${EVIDENCE_DIR}/desktop_1280x800.png` })

    // 桌面端撤销使列表条数 -1
    const row = page.locator(`.desktop-only [data-testid="authorized-app-${target!.grant_id}"]`)
    await expect(row).toBeVisible()
    await page.locator(`.desktop-only [data-testid="revoke-grant-${target!.grant_id}"]`).click()
    await page.locator('.confirm-dialog .confirm__btn--destructive').click()
    await expect(row).toHaveCount(0, { timeout: 10000 })
  })

  test('test_bdd_42_consent_deny_creates_no_grant_then_approve_creates_grant_and_visual_contract', async ({ page, request }) => {
    const adminToken = await loginApiAsAlice(request)
    const cid = `e2e-consent-42-${uniqueSuffix()}`
    await createEphemeralClient(adminToken, cid, 'Consent Test App')

    await loginBrowserAsAlice(page)
    await page.route(`${CALLBACK_URI}*`, async (route) => {
      await route.fulfill({ status: 200, contentType: 'text/plain', body: 'oauth-callback-ok' })
    })

    const grantsBefore = await listGrantsViaApi(adminToken)
    const countBefore = grantsBefore.filter((g) => g.client_id === cid).length

    // ① 打开确认页，校验 DOM 视觉契约后点击拒绝
    await page.goto(buildAuthorizeUrl({ clientId: cid, scope: 'read write', state: 'deny-step' }))
    const root = page.locator('[data-testid="oauth-consent-page"]')
    await expect(root).toHaveAttribute('data-consent-state', 'ready', { timeout: 15000 })

    const domContract = await page.evaluate(() => {
      const approve = document.querySelector('[data-testid="oauth-consent-approve"]') as HTMLElement | null
      const deny = document.querySelector('[data-testid="oauth-consent-deny"]') as HTMLElement | null
      const clientName = document.querySelector('[data-testid="oauth-consent-client-name"]') as HTMLElement | null
      const scopes = document.querySelector('[data-testid="oauth-consent-scopes"]') as HTMLElement | null
      if (!approve || !deny || !clientName || !scopes) return null
      const ar = approve.getBoundingClientRect()
      const dr = deny.getBoundingClientRect()
      const cr = clientName.getBoundingClientRect()
      const sr = scopes.getBoundingClientRect()
      return {
        sameParent: approve.parentElement === deny.parentElement,
        topDiff: Math.abs(ar.top - dr.top),
        noOverlap: cr.bottom <= sr.top || sr.bottom <= cr.top,
        noOverflow: document.documentElement.scrollWidth <= document.documentElement.clientWidth,
      }
    })
    expect(domContract).not.toBeNull()
    expect(domContract!.sameParent).toBe(true)
    expect(domContract!.topDiff).toBeLessThanOrEqual(1)
    expect(domContract!.noOverlap).toBe(true)
    expect(domContract!.noOverflow).toBe(true)

    await page.locator('[data-testid="oauth-consent-deny"]').click()
    await page.waitForURL(`${CALLBACK_URI}*`, { timeout: 15000 })
    expect(new URL(page.url()).searchParams.get('error')).toBe('access_denied')

    const grantsAfterDeny = await listGrantsViaApi(adminToken)
    expect(grantsAfterDeny.filter((g) => g.client_id === cid).length).toBe(countBefore)

    // ② 再次发起并选择同意
    const { code, verifier } = await completeConsentInBrowser(page, cid, 'read write')
    const token = await exchangeCodeForToken(cid, code, verifier)
    expect(token).toBeTruthy()

    const grantsAfterApprove = await listGrantsViaApi(adminToken)
    const created = grantsAfterApprove.find((g) => g.client_id === cid)
    expect(created).toBeTruthy()
    cleanupQueue.grantIds.push(created!.grant_id)
  })

  test('test_bdd_42_consent_seven_states_observable_via_data_consent_state', async ({ page, request }) => {
    const adminToken = await loginApiAsAlice(request)
    const cid = `e2e-states-${uniqueSuffix()}`
    await createEphemeralClient(adminToken, cid, 'States Test App')

    const root = page.locator('[data-testid="oauth-consent-page"]')

    // 1. unauthenticated（未登录）
    await page.goto(buildAuthorizeUrl({ clientId: cid }))
    await expect(root).toHaveAttribute('data-consent-state', 'unauthenticated', { timeout: 15000 })
    await expect(page.locator('[data-testid="oauth-consent-login"]')).toBeVisible()
    await expect(page.locator('[data-testid="oauth-consent-approve"]')).toHaveCount(0)

    // 登录后继续验证其余 6 态
    await loginBrowserAsAlice(page)

    // 2. invalid-client
    await page.goto(buildAuthorizeUrl({ clientId: 'non-existent-client-id' }))
    await expect(root).toHaveAttribute('data-consent-state', 'invalid-client', { timeout: 15000 })
    await expect(page.locator('[data-testid="oauth-consent-error"]')).toBeVisible()
    await expect(page.locator('[data-testid="oauth-consent-back"]')).toBeVisible()

    // 3. scope-forbidden
    await page.goto(buildAuthorizeUrl({ clientId: cid, scope: 'read admin' }))
    await expect(root).toHaveAttribute('data-consent-state', 'scope-forbidden', { timeout: 15000 })
    await expect(page.locator('[data-testid="oauth-consent-forbidden-scopes"]')).toBeVisible()
    await expect(page.locator('[data-testid="oauth-consent-approve"]')).toHaveCount(0)

    // 5. loading & 6. load-failed（受控延迟 + 失败拦截）
    let releaseContext!: () => void
    const contextHeld = new Promise<void>((r) => {
      releaseContext = r
    })
    let interceptOnce = true
    await page.route('**/api/v1/oauth/consent-context*', async (route) => {
      if (interceptOnce) {
        interceptOnce = false
        await contextHeld
        await route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ error: { message: 'Temporary failure' } }) })
        return
      }
      await route.continue()
    })
    await page.goto(buildAuthorizeUrl({ clientId: cid }))
    await expect(root).toHaveAttribute('data-consent-state', 'loading', { timeout: 10000 })
    await expect(page.locator('[data-testid="oauth-consent-skeleton"]')).toBeVisible()
    releaseContext()
    await expect(root).toHaveAttribute('data-consent-state', 'load-failed', { timeout: 10000 })
    await expect(page.locator('[data-testid="oauth-consent-retry"]')).toBeVisible()

    // 点击重试恢复到 ready，再验证 7. submitting
    await page.route(`${CALLBACK_URI}*`, async (route) => {
      await route.fulfill({ status: 200, contentType: 'text/plain', body: 'ok' })
    })
    await page.locator('[data-testid="oauth-consent-retry"]').click()
    await expect(root).toHaveAttribute('data-consent-state', 'ready', { timeout: 15000 })

    let releaseSubmit!: () => void
    const submitHeld = new Promise<void>((r) => {
      releaseSubmit = r
    })
    await page.route('**/api/v1/oauth/authorize/consent', async (route) => {
      await submitHeld
      await route.continue()
    })
    await page.locator('[data-testid="oauth-consent-approve"]').click()
    await expect(root).toHaveAttribute('data-consent-state', 'submitting', { timeout: 10000 })
    await expect(page.locator('[data-testid="oauth-consent-approve"]')).toBeDisabled()
    await expect(page.locator('[data-testid="oauth-consent-deny"]')).toBeDisabled()
    releaseSubmit()
    await page.waitForURL(`${CALLBACK_URI}*`, { timeout: 15000 })

    // 4. already-granted（同 user × client 再次打开确认页）
    await page.unroute('**/api/v1/oauth/authorize/consent')
    await page.goto(buildAuthorizeUrl({ clientId: cid }))
    await expect(root).toHaveAttribute('data-consent-state', 'already-granted', { timeout: 15000 })
    await expect(page.locator('[data-testid="oauth-consent-existing-notice"]')).toBeVisible()

    const grants = await listGrantsViaApi(adminToken)
    for (const g of grants) {
      if (g.client_id === cid) cleanupQueue.grantIds.push(g.grant_id)
    }
  })

  test('test_bdd_43_spa_routes_dual_accept_return_html_not_entry_slug', async () => {
    const anonCtx = await pwRequest.newContext({ baseURL: BASE_URL })
    try {
      for (const routePath of ['/settings', '/oauth/authorize']) {
        for (const accept of ['application/json', '*/*']) {
          const res = await anonCtx.get(routePath, { headers: { Accept: accept } })
          expect(res.status(), `${routePath} (${accept}) 应返回 200`).toBe(200)
          const ct = res.headers()['content-type'] || ''
          expect(ct, `${routePath} (${accept}) Content-Type 应为 text/html`).toContain('text/html')
          const body = await res.text()
          expect(body).not.toContain('Entry not found')
          expect(body).toContain('id="app"')
        }
      }
    } finally {
      await anonCtx.dispose()
    }
  })

  test('test_bdd_44_seed_mcp_client_and_authorize_yields_non_empty_settings', async ({ page, request }) => {
    const adminToken = await loginApiAsAlice(request)

    // 确认 seed-debug.py 已预置 client_id='mcp'
    const clientsRes = await request.get(`${BASE_URL}/api/v1/admin/oauth/clients`, {
      headers: { Authorization: `Bearer ${adminToken}` },
    })
    expect(clientsRes.status()).toBe(200)
    const clientsBody = await clientsRes.json()
    const clients: Array<{ client_id: string }> = Array.isArray(clientsBody)
      ? clientsBody
      : (clientsBody.items ?? clientsBody.clients ?? [])
    expect(clients.some((c) => c.client_id === 'mcp'), 'make debug-seed 应已预置 client_id="mcp"').toBe(true)

    await loginBrowserAsAlice(page)
    await completeConsentInBrowser(page, 'mcp', 'read write')

    const grants = await listGrantsViaApi(adminToken)
    const mcpGrant = grants.find((g) => g.client_id === 'mcp')
    expect(mcpGrant).toBeTruthy()
    cleanupQueue.grantIds.push(mcpGrant!.grant_id)

    await page.goto(`${BASE_URL}/settings?tab=authorized-apps`)
    const container = page.locator('.desktop-only [data-testid="authorized-apps-content"]')
    await expect(container).toBeVisible({ timeout: 15000 })
    await expect(page.locator('.desktop-only [data-testid="authorized-apps-empty"]')).toHaveCount(0)
    await expect(page.locator(`.desktop-only [data-testid="authorized-app-${mcpGrant!.grant_id}"]`)).toBeVisible()
  })

  test('test_bdd_45_consent_rejects_missing_csrf_and_cross_origin_without_grant', async ({ request }) => {
    const adminToken = await loginApiAsAlice(request)
    const cid = `e2e-csrf-45-${uniqueSuffix()}`
    await createEphemeralClient(adminToken, cid, 'CSRF Test App')

    // 使用独立 request context 登录 alice（持有真实 recteon_token Cookie）
    const victimCtx = await pwRequest.newContext({ baseURL: BASE_URL })
    try {
      const loginRes = await victimCtx.post('/api/v1/auth/login', {
        data: { username: ALICE_USER, password: ALICE_PASS },
      })
      expect(loginRes.status()).toBe(200)

      const { challenge } = makePkcePair()
      const ctxQuery = {
        response_type: 'code',
        client_id: cid,
        redirect_uri: CALLBACK_URI,
        scope: 'read write',
        state: 'csrf-state',
        code_challenge: challenge,
        code_challenge_method: 'S256',
      }
      const ctxRes = await victimCtx.get('/api/v1/oauth/consent-context', { params: ctxQuery })
      expect(ctxRes.status()).toBe(200)
      const ctxBody = await ctxRes.json()
      expect(ctxBody.csrf_token).toBeTruthy()

      const beforeCount = (await listGrantsViaApi(adminToken)).filter((g) => g.client_id === cid).length

      const consentPayload = {
        ...ctxQuery,
        ...(ctxBody.request_id ? { request_id: ctxBody.request_id } : {}),
        decision: 'approve',
      }

      // ① 缺 X-CSRF-Token 且跨源 Origin（仍携带受害者 Cookie）→ 403 且无 Grant
      const noCsrfRes = await victimCtx.post('/api/v1/oauth/authorize/consent', {
        headers: { Origin: 'https://evil.example' },
        data: consentPayload,
      })
      expect([400, 403]).toContain(noCsrfRes.status())
      expect((await listGrantsViaApi(adminToken)).filter((g) => g.client_id === cid).length).toBe(beforeCount)

      // ② 错误 X-CSRF-Token（同源）→ 403 且无 Grant
      const badCsrfRes = await victimCtx.post('/api/v1/oauth/authorize/consent', {
        headers: {
          Origin: BASE_URL,
          'X-CSRF-Token': 'tampered-csrf-token',
        },
        data: consentPayload,
      })
      expect([400, 403]).toContain(badCsrfRes.status())
      expect((await listGrantsViaApi(adminToken)).filter((g) => g.client_id === cid).length).toBe(beforeCount)

      // ③ 反向对照：同源 + 正确 X-CSRF-Token → 200 且产生 Grant（证明是 CSRF 校验生效）
      const validRes = await victimCtx.post('/api/v1/oauth/authorize/consent', {
        headers: {
          Origin: BASE_URL,
          'X-CSRF-Token': ctxBody.csrf_token as string,
        },
        data: consentPayload,
      })
      expect(validRes.status()).toBe(200)
      const afterGrants = (await listGrantsViaApi(adminToken)).filter((g) => g.client_id === cid)
      expect(afterGrants.length).toBe(beforeCount + 1)
      for (const g of afterGrants) cleanupQueue.grantIds.push(g.grant_id)
    } finally {
      await victimCtx.dispose()
    }
  })
})

// ============================================================================
// 移动 390×844（含 Pixel 5 393×727 与 360px 最小宽守卫）
// ============================================================================
test.describe('TPV0107 mobile 390x844', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('test_bdd_41_mobile_authorized_apps_reachable_touch_44px_and_revoke', async ({ page, request }) => {
    const adminToken = await loginApiAsAlice(request)
    const cid = `e2e-mob-41-${uniqueSuffix()}`
    await createEphemeralClient(adminToken, cid, 'Mobile Viewport App')

    await loginBrowserAsAlice(page)
    await completeConsentInBrowser(page, cid, 'read write')

    const grants = await listGrantsViaApi(adminToken)
    const target = grants.find((g) => g.client_id === cid)
    expect(target).toBeTruthy()
    cleanupQueue.grantIds.push(target!.grant_id)

    await page.goto(`${BASE_URL}/settings`)
    const mobileSection = page.locator('.mobile-only [data-testid="mobile-section-authorized-apps"]')
    await expect(mobileSection).toBeVisible({ timeout: 15000 })

    const container = page.locator('.mobile-only [data-testid="authorized-apps-content"]')
    await expect(container).toBeVisible({ timeout: 10000 })

    const revokeBtn = page.locator(`.mobile-only [data-testid="revoke-grant-${target!.grant_id}"]`)
    await expect(revokeBtn).toBeVisible()

    // 检查 390×844、Pixel 5 393×727 与 360px 最小宽均无横向溢出，且触摸目标 >= 44px、常显 opacity=1
    for (const vp of [
      { width: 393, height: 727 },
      { width: 360, height: 740 },
      { width: 390, height: 844 },
    ]) {
      await page.setViewportSize(vp)
      const metrics = await page.evaluate((gid) => {
        const docOk = document.documentElement.scrollWidth <= document.documentElement.clientWidth
        const cont = document.querySelector('.mobile-only [data-testid="authorized-apps-content"]') as HTMLElement | null
        const btn = document.querySelector(`.mobile-only [data-testid="revoke-grant-${gid}"]`) as HTMLElement | null
        const rect = btn ? btn.getBoundingClientRect() : null
        const opacity = btn ? getComputedStyle(btn).opacity : ''
        return {
          docOk,
          contOk: !!cont && cont.scrollWidth <= cont.clientWidth,
          btnHeight: rect ? rect.height : 0,
          opacity,
        }
      }, target!.grant_id)

      expect(metrics.docOk, `${vp.width}x${vp.height} 文档不应横向溢出`).toBe(true)
      expect(metrics.contOk, `${vp.width}x${vp.height} 容器不应横向溢出`).toBe(true)
      expect(metrics.btnHeight, `${vp.width}x${vp.height} 撤销按钮触摸高度须 >= 44px`).toBeGreaterThanOrEqual(44)
      expect(metrics.opacity, '移动端撤销按钮须常显（opacity === 1）').toBe('1')
    }

    // Scroll the target section into view first: a plain viewport screenshot
    // would only capture the top of the settings page (Profile/Security).
    await mobileSection.scrollIntoViewIfNeeded()
    await page.screenshot({ path: `${EVIDENCE_DIR}/mobile_390x844.png` })

    // 移动端执行撤销使列表条数 -1
    const row = page.locator(`.mobile-only [data-testid="authorized-app-${target!.grant_id}"]`)
    await revokeBtn.click()
    await page.locator('.confirm-dialog .confirm__btn--destructive').click()
    await expect(row).toHaveCount(0, { timeout: 10000 })
  })
})
