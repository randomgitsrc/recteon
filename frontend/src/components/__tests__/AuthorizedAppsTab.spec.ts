/**
 * AuthorizedAppsTab & SettingsView 已授权应用标签页单测（TPV0107 BDD-40 / BDD-41 / W-8 / W-11）
 *
 * 覆盖：
 * - api/oauth.ts 导出 listGrants / revokeGrant 契约与返回字段 { grant_id, client_id, client_name, scopes, created_at }
 * - AuthorizedAppsTab.vue 列表 3 列（client_name / scopes 'read · write' / TimeDisplay）+ .revoke-btn
 * - EmptyState 空态（authorized-apps-empty）
 * - 加载失败重试（authorized-apps-retry）
 * - 悲观撤销与回滚：in-flight 禁用按钮、成功移除行、失败保留行 + authorized-apps-retry 行内错误区
 * - SettingsView.vue 集成：桌面 .desktop-only [data-testid="tab-authorized-apps"] 与移动 .mobile-only [data-testid="mobile-section-authorized-apps"]
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref, computed, defineComponent, nextTick } from 'vue'

const settingsComponentFiles = import.meta.glob('../settings/*.vue')
const apiOAuthFiles = import.meta.glob('../../api/*.ts')

const AUTHORIZED_APPS_KEY = '../settings/AuthorizedAppsTab.vue'
const OAUTH_API_KEY = '../../api/oauth.ts'

const TransitionStub = defineComponent({
  props: ['name'],
  setup(_, { slots }) {
    return () => slots.default?.()
  },
})

function requireModuleKey(modules: Record<string, () => Promise<unknown>>, key: string, label: string) {
  expect(
    Object.prototype.hasOwnProperty.call(modules, key),
    `${label} 尚未实现（期望路径: ${key}）`,
  ).toBe(true)
}

function createAuthMocks() {
  const authState = ref<'loading' | 'authenticated' | 'anonymous'>('authenticated')
  const user = ref({
    id: 1,
    username: 'alice',
    displayName: 'Alice',
    isActive: true,
    isAdmin: false,
    createdAt: '2026-01-01T00:00:00Z',
  })
  return { authState, user }
}

function createToastMocks() {
  return {
    show: vi.fn(),
    success: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
    remove: vi.fn(),
    messages: ref([]),
  }
}

async function setupAuthorizedAppsTab(options: {
  listGrantsImpl?: ReturnType<typeof vi.fn>
  revokeGrantImpl?: ReturnType<typeof vi.fn>
} = {}) {
  requireModuleKey(settingsComponentFiles, AUTHORIZED_APPS_KEY, 'AuthorizedAppsTab.vue')
  requireModuleKey(apiOAuthFiles, OAUTH_API_KEY, 'api/oauth.ts')

  vi.resetModules()
  const { authState, user } = createAuthMocks()
  const toast = createToastMocks()
  const listGrants = options.listGrantsImpl ?? vi.fn().mockResolvedValue([])
  const revokeGrant = options.revokeGrantImpl ?? vi.fn().mockResolvedValue(undefined)

  vi.doMock('@/stores/auth', () => ({
    useAuthStore: () => ({
      user,
      authState,
      isAdmin: computed(() => user.value.isAdmin),
      isOwner: () => false,
    }),
  }))

  vi.doMock('@/composables/useToast', () => ({
    useToast: () => toast,
  }))

  vi.doMock('@/composables/useRelativeTime', () => ({
    useRelativeTime: () => ({
      relative: ref('just now'),
      full: ref('2026-11-29 00:00:00 UTC'),
      absolute: ref('2026-11-29'),
    }),
  }))

  vi.doMock('@/api/oauth', () => ({
    listGrants,
    revokeGrant,
    getConsentContext: vi.fn(),
    submitConsent: vi.fn(),
  }))

  const modPath = '../settings/' + 'AuthorizedAppsTab.vue'
  const mod = await import(/* @vite-ignore */ modPath)
  const wrapper = mount(mod.default, {
    attachTo: document.body,
    global: {
      plugins: [createPinia()],
      stubs: {
        Transition: TransitionStub,
      },
    },
  })
  await flushPromises()
  return { wrapper, listGrants, revokeGrant, toast }
}

describe('AuthorizedAppsTab & SettingsView integration (TPV0107 BDD-40 / BDD-41)', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    document.body.innerHTML = ''
    vi.clearAllMocks()
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('api/oauth.ts 导出 listGrants 与 revokeGrant 并满足返回项字段契约', async () => {
    requireModuleKey(apiOAuthFiles, OAUTH_API_KEY, 'api/oauth.ts')

    vi.resetModules()
    const sampleGrants = [
      {
        grant_id: 'g-1',
        client_id: 'mcp',
        client_name: 'Recteon MCP Server',
        scopes: ['read', 'write'],
        created_at: '2026-11-29T00:00:00Z',
      },
    ]
    const mockGet = vi.fn().mockResolvedValue({ data: { grants: sampleGrants } })
    const mockDelete = vi.fn().mockResolvedValue({ status: 204, data: null })
    vi.doMock('axios', () => ({
      default: {
        create: () => ({
          get: mockGet,
          post: vi.fn(),
          delete: mockDelete,
          interceptors: { response: { use: vi.fn() } },
        }),
      },
    }))

    const apiPath = '../../api/' + 'oauth.ts'
    const oauthApi = await import(/* @vite-ignore */ apiPath)
    expect(typeof oauthApi.listGrants).toBe('function')
    expect(typeof oauthApi.revokeGrant).toBe('function')

    const items = await oauthApi.listGrants()
    expect(Array.isArray(items)).toBe(true)
    expect(items.length).toBeGreaterThan(0)
    const first = items[0]
    expect(first).toHaveProperty('grant_id')
    expect(first).toHaveProperty('client_id')
    expect(first).toHaveProperty('client_name')
    expect(first).toHaveProperty('scopes')
    expect(first).toHaveProperty('created_at')
  })

  it('BDD-40: 渲染 2 条已授权应用记录（client_name / read · write / TimeDisplay / .revoke-btn）', async () => {
    const grants = [
      {
        grant_id: '101',
        client_id: 'mcp',
        client_name: 'Recteon MCP Server',
        scopes: ['read', 'write'],
        created_at: '2026-11-29T08:00:00Z',
      },
      {
        grant_id: '102',
        client_id: 'cli-sync',
        client_name: 'CLI Sync Tool',
        scopes: ['read'],
        created_at: '2026-11-28T08:00:00Z',
      },
    ]
    const { wrapper } = await setupAuthorizedAppsTab({
      listGrantsImpl: vi.fn().mockResolvedValue(grants),
    })

    expect(wrapper.find('[data-testid="authorized-apps-content"]').exists()).toBe(true)

    const row1 = wrapper.find('[data-testid="authorized-app-101"]')
    const row2 = wrapper.find('[data-testid="authorized-app-102"]')
    expect(row1.exists()).toBe(true)
    expect(row2.exists()).toBe(true)

    expect(wrapper.find('[data-testid="authorized-app-101-name"]').text()).toContain('Recteon MCP Server')
    expect(wrapper.find('[data-testid="authorized-app-101-scope"]').text()).toContain('read · write')
    expect(wrapper.find('[data-testid="authorized-app-101-created"] [data-testid="time-display"]').exists()).toBe(true)

    const revokeBtn = wrapper.find('[data-testid="revoke-grant-101"]')
    expect(revokeBtn.exists()).toBe(true)
    expect(revokeBtn.classes()).toContain('revoke-btn')

    wrapper.unmount()
  })

  it('BDD-40 / BDD-44: 无授权记录时渲染 EmptyState（authorized-apps-empty）', async () => {
    const { wrapper } = await setupAuthorizedAppsTab({
      listGrantsImpl: vi.fn().mockResolvedValue([]),
    })

    expect(wrapper.find('[data-testid="authorized-apps-empty"]').exists()).toBe(true)
    expect(wrapper.find('.empty-state').exists()).toBe(true)

    wrapper.unmount()
  })

  it('BDD-40 / W-11: 悲观撤销——in-flight 禁用按钮，成功后从 2 条变为 1 条', async () => {
    const grants = [
      {
        grant_id: '101',
        client_id: 'mcp',
        client_name: 'Recteon MCP Server',
        scopes: ['read', 'write'],
        created_at: '2026-11-29T08:00:00Z',
      },
      {
        grant_id: '102',
        client_id: 'cli-sync',
        client_name: 'CLI Sync Tool',
        scopes: ['read'],
        created_at: '2026-11-28T08:00:00Z',
      },
    ]
    let resolveRevoke!: () => void
    const revokePromise = new Promise<void>((resolve) => {
      resolveRevoke = resolve
    })
    const revokeGrant = vi.fn().mockReturnValue(revokePromise)

    const { wrapper } = await setupAuthorizedAppsTab({
      listGrantsImpl: vi.fn().mockResolvedValue(grants),
      revokeGrantImpl: revokeGrant,
    })

    await wrapper.find('[data-testid="revoke-grant-101"]').trigger('click')
    await flushPromises()

    const confirmBtn = document.body.querySelector<HTMLElement>('.confirm__btn--destructive')
    expect(confirmBtn, '应弹出 destructive ConfirmDialog').not.toBeNull()
    confirmBtn!.click()
    await nextTick()

    expect(revokeGrant).toHaveBeenCalledWith('101')
    const btnInFlight = wrapper.find('[data-testid="revoke-grant-101"]')
    expect(btnInFlight.exists()).toBe(true)
    expect((btnInFlight.element as HTMLButtonElement).disabled).toBe(true)

    resolveRevoke()
    await flushPromises()

    expect(wrapper.find('[data-testid="authorized-app-101"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="authorized-app-102"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('W-11: 悲观撤销失败时保留行并显示 authorized-apps-retry 行内错误区', async () => {
    const grants = [
      {
        grant_id: '101',
        client_id: 'mcp',
        client_name: 'Recteon MCP Server',
        scopes: ['read', 'write'],
        created_at: '2026-11-29T08:00:00Z',
      },
    ]
    const revokeGrant = vi.fn().mockRejectedValue(new Error('Network error'))

    const { wrapper, toast } = await setupAuthorizedAppsTab({
      listGrantsImpl: vi.fn().mockResolvedValue(grants),
      revokeGrantImpl: revokeGrant,
    })

    await wrapper.find('[data-testid="revoke-grant-101"]').trigger('click')
    await flushPromises()

    const confirmBtn = document.body.querySelector<HTMLElement>('.confirm__btn--destructive')
    expect(confirmBtn).not.toBeNull()
    confirmBtn!.click()
    await flushPromises()

    // 失败回滚：行仍保留，按钮恢复可点，且有行内错误/重试区（不依赖 3s toast）
    expect(wrapper.find('[data-testid="authorized-app-101"]').exists()).toBe(true)
    expect((wrapper.find('[data-testid="revoke-grant-101"]').element as HTMLButtonElement).disabled).toBe(false)
    expect(wrapper.find('[data-testid="authorized-apps-retry"]').exists()).toBe(true)
    expect(toast.error.mock.calls.length + toast.show.mock.calls.length).toBeGreaterThan(0)

    wrapper.unmount()
  })

  it('listGrants 加载失败时显示 authorized-apps-retry，点击后重新加载成功', async () => {
    const listGrants = vi
      .fn()
      .mockRejectedValueOnce(new Error('500 Internal Server Error'))
      .mockResolvedValueOnce([
        {
          grant_id: '201',
          client_id: 'mcp',
          client_name: 'Recteon MCP Server',
          scopes: ['read'],
          created_at: '2026-11-29T08:00:00Z',
        },
      ])

    const { wrapper } = await setupAuthorizedAppsTab({ listGrantsImpl: listGrants })

    const retryBtn = wrapper.find('[data-testid="authorized-apps-retry"]')
    expect(retryBtn.exists()).toBe(true)

    await retryBtn.trigger('click')
    await flushPromises()

    expect(listGrants).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="authorized-app-201"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('BDD-41: SettingsView 包含桌面 tab-authorized-apps 与移动 mobile-section-authorized-apps', async () => {
    vi.resetModules()
    const { authState, user } = createAuthMocks()
    const currentQuery = ref<Record<string, string>>({ tab: 'profile' })

    vi.doMock('@/stores/auth', () => ({
      useAuthStore: () => ({
        user,
        authState,
        isAdmin: computed(() => false),
        isOwner: () => false,
      }),
    }))

    vi.doMock('@/stores/theme', () => ({
      useThemeStore: () => ({ theme: 'dark', toggle: vi.fn() }),
    }))

    vi.doMock('@/composables/useToast', () => ({
      useToast: () => createToastMocks(),
    }))

    vi.doMock('vue-router', async (importOriginal) => {
      const actual = await importOriginal<typeof import('vue-router')>()
      return {
        ...actual,
        useRoute: () => ({
          path: '/settings',
          query: currentQuery.value,
          params: {},
        }),
        useRouter: () => ({
          replace: vi.fn((loc: { query?: Record<string, string> }) => {
            if (loc?.query) currentQuery.value = loc.query
          }),
          push: vi.fn(),
        }),
      }
    })

    if (Object.prototype.hasOwnProperty.call(apiOAuthFiles, OAUTH_API_KEY)) {
      vi.doMock('@/api/oauth', () => ({
        listGrants: vi.fn().mockResolvedValue([]),
        revokeGrant: vi.fn().mockResolvedValue(undefined),
        getConsentContext: vi.fn(),
        submitConsent: vi.fn(),
      }))
    }

    const SettingsView = (await import('@/views/SettingsView.vue')).default
    const wrapper = mount(SettingsView, {
      global: {
        plugins: [createPinia()],
        stubs: {
          Transition: TransitionStub,
          RouterLink: true,
          ProfileTab: true,
          SecurityTab: true,
          ApiKeySettingsTab: true,
          UserManagerTab: true,
        },
      },
    })
    await flushPromises()

    const desktopTab = wrapper.find('.desktop-only [data-testid="tab-authorized-apps"]')
    expect(desktopTab.exists(), 'SettingsView 桌面端应有 tab-authorized-apps').toBe(true)
    expect(desktopTab.text()).toContain('Authorized Apps')

    const mobileSection = wrapper.find('.mobile-only [data-testid="mobile-section-authorized-apps"]')
    expect(mobileSection.exists(), 'SettingsView 移动端应有 mobile-section-authorized-apps').toBe(true)

    await desktopTab.trigger('click')
    await nextTick()
    expect(wrapper.find('.desktop-only [data-testid="authorized-apps-content"]').exists()).toBe(true)

    wrapper.unmount()
  })
})
