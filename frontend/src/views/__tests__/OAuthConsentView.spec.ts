/**
 * OAuthConsentView & /oauth/authorize 路由单测（TPV0107 BDD-42 / BDD-43 / BDD-45 / B-3a / W-8）
 *
 * 覆盖：
 * - router.ts 注册 /oauth/authorize 且位于 /:slug 之前（BDD-43）
 * - OAuthConsentView.vue 透传 route.query 7 个 OAuth 参数给 getConsentContext()（W-8）
 * - 根元素 [data-testid="oauth-consent-page"] 的 data-consent-state 全状态机：
 *   unauthenticated / invalid-client / scope-forbidden / already-granted /
 *   loading / load-failed / ready / submitting / approved / denied（B-3a 七态 + 正常/完成态）
 * - 未登录态点击去登录打开 LoginDialog，登录后自动重试上下文
 * - 同意/拒绝提交携带 csrf_token（X-CSRF-Token）、in-flight 双按钮禁用、失败留在当前页并显示 oauth-consent-submit-error
 * - api/oauth.ts::submitConsent 请求携带 X-CSRF-Token 头（BDD-45）
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref, computed, defineComponent, nextTick } from 'vue'

const viewFiles = import.meta.glob('../*.vue')
const apiOAuthFiles = import.meta.glob('../../api/*.ts')

const CONSENT_VIEW_KEY = '../OAuthConsentView.vue'
const OAUTH_API_KEY = '../../api/oauth.ts'

const TransitionStub = defineComponent({
  props: ['name'],
  setup(_, { slots }) {
    return () => slots.default?.()
  },
})

const FULL_OAUTH_QUERY = {
  response_type: 'code',
  client_id: 'mcp',
  redirect_uri: 'http://127.0.0.1:8889/callback',
  scope: 'read write',
  state: 'state-xyz',
  code_challenge: 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM',
  code_challenge_method: 'S256',
}

function requireModuleKey(modules: Record<string, () => Promise<unknown>>, key: string, label: string) {
  expect(
    Object.prototype.hasOwnProperty.call(modules, key),
    `${label} 尚未实现（期望路径: ${key}）`,
  ).toBe(true)
}

async function setupConsentView(options: {
  initialAuthState?: 'loading' | 'authenticated' | 'anonymous'
  query?: Record<string, string>
  getConsentContextImpl?: ReturnType<typeof vi.fn>
  submitConsentImpl?: ReturnType<typeof vi.fn>
} = {}) {
  requireModuleKey(viewFiles, CONSENT_VIEW_KEY, 'OAuthConsentView.vue')
  requireModuleKey(apiOAuthFiles, OAUTH_API_KEY, 'api/oauth.ts')

  vi.resetModules()

  const authState = ref<'loading' | 'authenticated' | 'anonymous'>(options.initialAuthState ?? 'authenticated')
  const user = ref<Record<string, unknown> | null>(
    authState.value === 'authenticated'
      ? { id: 1, username: 'alice', displayName: 'Alice', isActive: true, isAdmin: false }
      : null,
  )
  const toast = {
    show: vi.fn(),
    success: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
    remove: vi.fn(),
    messages: ref([]),
  }

  const getConsentContext =
    options.getConsentContextImpl ??
    vi.fn().mockResolvedValue({
      client_id: 'mcp',
      client_name: 'Recteon MCP Server',
      scopes: ['read', 'write'],
      csrf_token: 'csrf-token-123',
      expires_at: '2026-11-29T12:00:00Z',
      already_granted: false,
    })

  const submitConsent =
    options.submitConsentImpl ??
    vi.fn().mockResolvedValue({
      redirect_to: 'http://127.0.0.1:8889/callback?code=auth-code-1&state=state-xyz',
    })

  vi.doMock('@/stores/auth', () => ({
    useAuthStore: () => ({
      user,
      authState,
      isAdmin: computed(() => false),
      isOwner: () => false,
      login: vi.fn(async () => {
        user.value = { id: 1, username: 'alice', displayName: 'Alice', isActive: true, isAdmin: false }
        authState.value = 'authenticated'
      }),
    }),
  }))

  vi.doMock('@/composables/useToast', () => ({
    useToast: () => toast,
  }))

  const routerPush = vi.fn()
  vi.doMock('vue-router', async (importOriginal) => {
    const actual = await importOriginal<typeof import('vue-router')>()
    return {
      ...actual,
      useRoute: () => ({
        path: '/oauth/authorize',
        query: options.query ?? { ...FULL_OAUTH_QUERY },
        params: {},
      }),
      useRouter: () => ({
        push: routerPush,
        replace: vi.fn(),
      }),
    }
  })

  vi.doMock('@/api/oauth', () => ({
    getConsentContext,
    submitConsent,
    listGrants: vi.fn(),
    revokeGrant: vi.fn(),
  }))

  const viewPath = '../' + 'OAuthConsentView.vue'
  const mod = await import(/* @vite-ignore */ viewPath)
  const wrapper = mount(mod.default, {
    global: {
      plugins: [createPinia()],
      stubs: {
        Transition: TransitionStub,
        RouterLink: true,
        LoginDialog: defineComponent({
          name: 'LoginDialog',
          props: ['visible', 'allowRegistration'],
          emits: ['update:visible', 'success'],
          template: '<div v-if="visible" data-testid="mock-login-dialog" />',
        }),
      },
    },
  })

  await flushPromises()
  return { wrapper, authState, user, getConsentContext, submitConsent, toast, routerPush }
}

describe('OAuthConsentView & /oauth/authorize route (TPV0107 BDD-42 / BDD-43 / BDD-45)', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
  })

  it('BDD-43: router.ts 注册 /oauth/authorize 且位于 /:slug 之前', async () => {
    const router = (await import('@/router')).default
    const routes = router.getRoutes()
    const oauthIndex = routes.findIndex((r) => r.path === '/oauth/authorize')
    const slugIndex = routes.findIndex((r) => r.path === '/:slug')

    expect(oauthIndex, '/oauth/authorize 路由尚未注册').toBeGreaterThanOrEqual(0)
    expect(slugIndex).toBeGreaterThanOrEqual(0)
    expect(oauthIndex).toBeLessThan(slugIndex)

    const resolved = router.resolve('/oauth/authorize?client_id=mcp&response_type=code')
    expect(resolved.matched[0]?.path).toBe('/oauth/authorize')
    expect(resolved.name).not.toBe('detail')
    expect(resolved.name).not.toBe('not-found')
  })

  it('W-8 / BDD-45: api/oauth.ts 导出 getConsentContext 与 submitConsent 且携带 X-CSRF-Token 头', async () => {
    requireModuleKey(apiOAuthFiles, OAUTH_API_KEY, 'api/oauth.ts')

    vi.resetModules()
    const mockPost = vi.fn().mockResolvedValue({
      data: { redirect_to: 'http://127.0.0.1:8889/callback?code=c1&state=s1' },
    })
    const mockGet = vi.fn().mockResolvedValue({
      data: {
        client_id: 'mcp',
        client_name: 'Recteon MCP Server',
        scopes: ['read', 'write'],
        csrf_token: 'csrf-xyz',
      },
    })
    vi.doMock('axios', () => ({
      default: {
        create: () => ({
          get: mockGet,
          post: mockPost,
          delete: vi.fn(),
          interceptors: { response: { use: vi.fn() } },
        }),
      },
    }))

    const apiPath = '../../api/' + 'oauth.ts'
    const oauthApi = await import(/* @vite-ignore */ apiPath)
    expect(typeof oauthApi.getConsentContext).toBe('function')
    expect(typeof oauthApi.submitConsent).toBe('function')

    await oauthApi.submitConsent(
      {
        decision: 'approve',
        client_id: 'mcp',
        csrf_token: 'csrf-xyz',
      },
      'csrf-xyz',
    )
    expect(mockPost).toHaveBeenCalledTimes(1)
    const callConfig = mockPost.mock.calls[0]?.[2] ?? mockPost.mock.calls[0]?.[1]
    const serialized = JSON.stringify(mockPost.mock.calls[0])
    expect(serialized).toContain('csrf-xyz')
    expect(
      callConfig?.headers?.['X-CSRF-Token'] === 'csrf-xyz' ||
        serialized.includes('X-CSRF-Token'),
      'submitConsent 必须通过 X-CSRF-Token 请求头携带 csrf_token',
    ).toBe(true)
  })

  it('W-8: OAuthConsentView 将 route.query 的 7 个 OAuth 参数原样透传给 getConsentContext()', async () => {
    const getConsentContext = vi.fn().mockResolvedValue({
      client_id: 'mcp',
      client_name: 'Recteon MCP Server',
      scopes: ['read', 'write'],
      csrf_token: 'csrf-123',
      already_granted: false,
    })

    await setupConsentView({ getConsentContextImpl: getConsentContext })

    expect(getConsentContext).toHaveBeenCalledTimes(1)
    const passed = getConsentContext.mock.calls[0][0] as Record<string, unknown>
    for (const [key, val] of Object.entries(FULL_OAUTH_QUERY)) {
      expect(passed[key], `缺少透传参数 ${key}`).toBe(val)
    }
  })

  it('B-3a 状态 1 (unauthenticated): 匿名访问渲染 oauth-consent-login 且不渲染同意/拒绝按钮，登录后重新拉取上下文', async () => {
    const getConsentContext = vi.fn().mockResolvedValue({
      client_id: 'mcp',
      client_name: 'Recteon MCP Server',
      scopes: ['read'],
      csrf_token: 'csrf-after-login',
      already_granted: false,
    })

    const { wrapper, authState, user } = await setupConsentView({
      initialAuthState: 'anonymous',
      getConsentContextImpl: getConsentContext,
    })

    const root = wrapper.find('[data-testid="oauth-consent-page"]')
    expect(root.exists()).toBe(true)
    expect(root.attributes('data-consent-state')).toBe('unauthenticated')
    expect(wrapper.find('[data-testid="oauth-consent-login"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="oauth-consent-approve"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="oauth-consent-deny"]').exists()).toBe(false)

    await wrapper.find('[data-testid="oauth-consent-login"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="mock-login-dialog"]').exists()).toBe(true)

    user.value = { id: 1, username: 'alice' }
    authState.value = 'authenticated'
    await flushPromises()

    expect(getConsentContext).toHaveBeenCalled()
    expect(root.attributes('data-consent-state')).toBe('ready')

    wrapper.unmount()
  })

  it('B-3a 状态 2 (invalid-client): client/redirect_uri 无效时显示错误与返回首页，不显示 client 名称与操作按钮', async () => {
    const getConsentContext = vi.fn().mockRejectedValue({
      response: {
        status: 400,
        data: { error: { code: 'invalid_client', message: 'Invalid client_id or redirect_uri' } },
      },
    })

    const { wrapper } = await setupConsentView({ getConsentContextImpl: getConsentContext })

    const root = wrapper.find('[data-testid="oauth-consent-page"]')
    expect(root.attributes('data-consent-state')).toBe('invalid-client')
    expect(wrapper.find('[data-testid="oauth-consent-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="oauth-consent-back"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="oauth-consent-approve"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="oauth-consent-deny"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="oauth-consent-client-name"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('B-3a 状态 3 (scope-forbidden): 请求不可授予 scope 时显示 oauth-consent-forbidden-scopes 且禁止同意/拒绝', async () => {
    const getConsentContext = vi.fn().mockRejectedValue({
      response: {
        status: 400,
        data: {
          error: {
            code: 'scope_forbidden',
            message: 'Requested scope is forbidden',
            forbidden_scopes: ['admin', 'apikeys'],
          },
        },
      },
    })

    const { wrapper } = await setupConsentView({
      query: { ...FULL_OAUTH_QUERY, scope: 'read admin' },
      getConsentContextImpl: getConsentContext,
    })

    const root = wrapper.find('[data-testid="oauth-consent-page"]')
    expect(root.attributes('data-consent-state')).toBe('scope-forbidden')
    expect(wrapper.find('[data-testid="oauth-consent-forbidden-scopes"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="oauth-consent-approve"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="oauth-consent-deny"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('B-3a 状态 4 (already-granted): 已有有效授权时显示 oauth-consent-existing-notice 并允许继续同意/拒绝', async () => {
    const getConsentContext = vi.fn().mockResolvedValue({
      client_id: 'mcp',
      client_name: 'Recteon MCP Server',
      scopes: ['read', 'write'],
      csrf_token: 'csrf-existing',
      already_granted: true,
    })

    const { wrapper } = await setupConsentView({ getConsentContextImpl: getConsentContext })

    const root = wrapper.find('[data-testid="oauth-consent-page"]')
    expect(root.attributes('data-consent-state')).toBe('already-granted')
    expect(wrapper.find('[data-testid="oauth-consent-existing-notice"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="oauth-consent-client-name"]').text()).toContain('Recteon MCP Server')
    expect(wrapper.find('[data-testid="oauth-consent-approve"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="oauth-consent-deny"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('B-3a 状态 5 & 6 (loading / load-failed): 加载中显示骨架，失败显示重试按钮且重试可恢复', async () => {
    let rejectFirst!: (err: unknown) => void
    const firstPromise = new Promise((_, reject) => {
      rejectFirst = reject
    })

    const getConsentContext = vi
      .fn()
      .mockReturnValueOnce(firstPromise)
      .mockResolvedValueOnce({
        client_id: 'mcp',
        client_name: 'Recteon MCP Server',
        scopes: ['read'],
        csrf_token: 'csrf-retry',
        already_granted: false,
      })

    const { wrapper } = await setupConsentView({ getConsentContextImpl: getConsentContext })

    const root = wrapper.find('[data-testid="oauth-consent-page"]')
    expect(root.attributes('data-consent-state')).toBe('loading')
    expect(wrapper.find('[data-testid="oauth-consent-skeleton"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="oauth-consent-approve"]').exists()).toBe(false)

    rejectFirst(new Error('503 Service Unavailable'))
    await flushPromises()

    expect(root.attributes('data-consent-state')).toBe('load-failed')
    const retryBtn = wrapper.find('[data-testid="oauth-consent-retry"]')
    expect(retryBtn.exists()).toBe(true)

    await retryBtn.trigger('click')
    await flushPromises()

    expect(getConsentContext).toHaveBeenCalledTimes(2)
    expect(root.attributes('data-consent-state')).toBe('ready')

    wrapper.unmount()
  })

  it('B-3a 状态 7 + BDD-42/BDD-45: 同意与拒绝提交期间双按钮禁用、传 csrf_token、成功后分别进入 approved/denied；提交失败保留页面并显示错误', async () => {
    let resolveSubmit!: (val: unknown) => void
    const submitPromise = new Promise((resolve) => {
      resolveSubmit = resolve
    })
    const submitConsent = vi.fn().mockReturnValueOnce(submitPromise)

    const { wrapper } = await setupConsentView({ submitConsentImpl: submitConsent })

    const root = wrapper.find('[data-testid="oauth-consent-page"]')
    expect(root.attributes('data-consent-state')).toBe('ready')
    expect(wrapper.find('[data-testid="oauth-consent-client-name"]').text()).toContain('Recteon MCP Server')
    expect(wrapper.find('[data-testid="oauth-consent-scopes"]').text()).toContain('read')

    await wrapper.find('[data-testid="oauth-consent-approve"]').trigger('click')
    await nextTick()

    expect(root.attributes('data-consent-state')).toBe('submitting')
    expect((wrapper.find('[data-testid="oauth-consent-approve"]').element as HTMLButtonElement).disabled).toBe(true)
    expect((wrapper.find('[data-testid="oauth-consent-deny"]').element as HTMLButtonElement).disabled).toBe(true)
    expect(JSON.stringify(submitConsent.mock.calls[0])).toContain('csrf-token-123')

    resolveSubmit({ redirect_to: 'http://127.0.0.1:8889/callback?code=ok&state=state-xyz' })
    await flushPromises()
    expect(root.attributes('data-consent-state')).toBe('approved')

    // 拒绝分支
    const denySubmit = vi.fn().mockResolvedValueOnce({
      redirect_to: 'http://127.0.0.1:8889/callback?error=access_denied&state=state-xyz',
    })
    const denyCtx = await setupConsentView({ submitConsentImpl: denySubmit })
    await denyCtx.wrapper.find('[data-testid="oauth-consent-deny"]').trigger('click')
    await flushPromises()
    expect(denyCtx.wrapper.find('[data-testid="oauth-consent-page"]').attributes('data-consent-state')).toBe('denied')
    denyCtx.wrapper.unmount()

    // 提交失败分支（例如 CSRF 403 / 500）
    const failSubmit = vi.fn().mockRejectedValueOnce({
      response: { status: 403, data: { error: { code: 'csrf_invalid', message: 'Invalid CSRF token' } } },
    })
    const failCtx = await setupConsentView({ submitConsentImpl: failSubmit })
    await failCtx.wrapper.find('[data-testid="oauth-consent-approve"]').trigger('click')
    await flushPromises()

    expect(failCtx.wrapper.find('[data-testid="oauth-consent-submit-error"]').exists()).toBe(true)
    expect((failCtx.wrapper.find('[data-testid="oauth-consent-approve"]').element as HTMLButtonElement).disabled).toBe(false)
    failCtx.wrapper.unmount()

    wrapper.unmount()
  })
})
