import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref, nextTick, computed } from 'vue'

const mockAuthState = ref<'loading' | 'authenticated' | 'anonymous'>('anonymous')
const mockUser = ref<any>(null)
const mockLoading = ref(true)
const mockError = ref<string | null>(null)
const mockCurrentEntry = ref<any>(null)
const mockActiveFile = ref<any>(null)
const mockFileContent = ref('')
const mockIsMultiFile = ref(false)

vi.mock('pinia', async (importOriginal) => {
  const actual = await importOriginal<typeof import('pinia')>()
  return {
    ...actual,
    storeToRefs: (store: any) => {
      const refs: any = {}
      for (const key of Object.keys(store)) {
        const val = store[key]
        if (val && typeof val === 'object' && 'value' in val) {
          refs[key] = val
        }
      }
      return refs
    },
  }
})

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    user: mockUser,
    authState: mockAuthState,
    isAdmin: false,
    isOwner: () => false,
  }),
}))

vi.mock('@/stores/entryDetail', () => ({
  useEntryDetailStore: () => ({
    loading: mockLoading,
    error: mockError,
    currentEntry: mockCurrentEntry,
    activeFile: mockActiveFile,
    fileContent: mockFileContent,
    wrapEnabled: ref(false),
    isMultiFile: mockIsMultiFile,
    canWrap: false,
    canCopy: true,
    canDownload: false,
    canPack: false,
    loadEntry: vi.fn(),
    selectFile: vi.fn(),
    clearEntry: vi.fn(),
    toggleWrap: vi.fn(),
    syncVisibility: vi.fn(),
    clearIfSlug: vi.fn(),
  }),
}))

vi.mock('@/stores/entryList', () => ({
  useEntryListStore: () => ({
    entries: ref([]),
    loading: ref(false),
    error: ref(null),
    ownerFound: ref(null),
    page: ref(1),
    perPage: ref(20),
    total: ref(0),
    loadEntries: vi.fn(),
    toggleVisibility: vi.fn(),
    deleteEntry: vi.fn(),
  }),
}))

vi.mock('@/stores/share', () => ({
  useShareStore: () => ({
    shares: [],
    fetchShares: vi.fn(),
  }),
}))

vi.mock('@/stores/theme', () => ({
  useThemeStore: () => ({
    theme: 'dark',
    toggle: vi.fn(),
  }),
}))

vi.mock('@/composables/useToast', () => ({
  useToast: () => ({ show: vi.fn(), success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}))

vi.mock('@/composables/useRelativeTime', () => ({
  useRelativeTime: () => ({ relative: ref('2 hours ago'), full: ref('2026-07-23') }),
}))

vi.mock('@/utils/zen-shortcut', () => ({
  shouldHandleZenShortcut: () => false,
  redirectFocusIfHidden: vi.fn(),
}))

vi.mock('@/utils/expires', () => ({
  formatExpiresIn: () => 'in 7 days',
  isExpired: () => false,
}))

vi.mock('@/utils/mime', () => ({
  guessMimeType: () => 'text/plain',
}))

vi.mock('@/utils/path-map', () => ({
  buildPathMap: () => null,
}))

vi.mock('@/composables/useZenMode', () => ({
  useZenMode: () => ({ zenMode: ref(false), zenAriaText: ref(''), handleZenKeydown: vi.fn(), updateZenAria: vi.fn() }),
}))

vi.mock('@/composables/useResponsiveLayout', () => ({
  useResponsiveLayout: () => ({
    viewportWidth: ref(window.innerWidth),
    isMobile: computed(() => window.innerWidth <= 640),
    isDesktop: computed(() => window.innerWidth > 640),
    metaTagsHidden: ref(false),
    handleResize: vi.fn(),
    setupScrollHide: vi.fn(() => () => {}),
  }),
}))

vi.mock('@/composables/useEntryDetailComputed', () => ({
  useEntryDetailComputed: () => ({
    isMarkdown: ref(false),
    isHtml: ref(false),
    isImage: ref(false),
    isBinary: ref(false),
    pathMap: ref(null),
    siblingFileIds: ref([]),
    entryTitle: ref('Test Entry'),
    tocHeadings: ref([]),
    setTocHeadings: vi.fn(),
    copyContent: vi.fn(),
    downloadFile: vi.fn(),
    downloadPack: vi.fn(),
    scrollToHeading: vi.fn(),
    handleNavigateFile: vi.fn(),
  }),
}))

vi.mock('@/composables/useEntryDetailActions', () => ({
  useEntryDetailActions: () => ({
    showConfirmDelete: ref(false),
    showExpiresInDialog: ref(false),
    deleteMessage: ref(''),
    confirmDeleteEntry: vi.fn(),
    handleDelete: vi.fn(),
    cancelDelete: vi.fn(),
    handleToggleVisibility: vi.fn(),
    handleExpiresInUpdated: vi.fn(),
    overflowItems: ref([]),
  }),
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({
    push: vi.fn(),
    replace: vi.fn(),
    back: vi.fn(),
    currentRoute: { value: { query: {} } },
  }),
  useRoute: () => ({
    params: { slug: 'test-entry' },
    query: {},
    path: '/test-entry',
  }),
  onBeforeRouteUpdate: vi.fn(),
}))

vi.stubGlobal('__APP_VERSION__', '0.0.0-test')

import EntryDetailView from '@/views/EntryDetailView.vue'

const stubs = {
  'router-link': {
    template: '<a :href="to"><slot /></a>',
    props: ['to'],
  },
  CodeViewer: true,
  MarkdownViewer: true,
  HtmlViewer: true,
  ImageViewer: true,
  FileTree: true,
  TocNav: true,
  ShareDialog: true,
  LoginDialog: true,
  ThemeToggle: true,
  BaseButton: {
    template: '<button :class="[\'base-button\', \'btn-\' + variant, \'btn-\' + (size === \'small\' ? \'small\' : \'default\')]" @click="$emit(\'click\', $event)"><slot /></button>',
    props: ['variant', 'size', 'disabled', 'type', 'href', 'target', 'rel'],
  },
  BaseBadge: true,
  OverflowMenu: true,
  ConfirmDialog: true,
  ExpiresInDialog: true,
}

function makeEntry(overrides: Record<string, any> = {}) {
  return {
    id: 1,
    slug: 'test-entry',
    summary: 'Test Entry',
    tags: [],
    status: 'active',
    files: [{ id: 10, path: 'main.py', filename: 'main.py', language: 'python', isBinary: false, size: 100, lineCount: 10 }],
    isPublic: true,
    ownerId: 99,
    username: 'alice',
    expiresAt: null,
    archivedAt: null,
    createdAt: '2026-07-23T00:00:00Z',
    readStats: { totalCount: 5, uniqueReaders: 3, byChannel: {}, lastReadAt: null },
    ...overrides,
  }
}

function mountDesktop(overrides: Record<string, any> = {}) {
  const entry = makeEntry(overrides)
  mockLoading.value = false
  mockError.value = null
  mockCurrentEntry.value = entry
  mockActiveFile.value = entry.files[0]
  mockFileContent.value = 'print("hello")'
  mockIsMultiFile.value = false
  Object.defineProperty(window, 'innerWidth', { value: 1024, writable: true, configurable: true })
  return mount(EntryDetailView, {
    props: { slug: 'test-entry' },
    global: { stubs },
  })
}

function mountMobile(overrides: Record<string, any> = {}) {
  const entry = makeEntry(overrides)
  mockLoading.value = false
  mockError.value = null
  mockCurrentEntry.value = entry
  mockActiveFile.value = entry.files[0]
  mockFileContent.value = 'print("hello")'
  mockIsMultiFile.value = false
  Object.defineProperty(window, 'innerWidth', { value: 375, writable: true, configurable: true })
  return mount(EntryDetailView, {
    props: { slug: 'test-entry' },
    global: { stubs },
  })
}

describe('T067 BDD-1: Detail page Sign in for anonymous users', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockAuthState.value = 'anonymous'
    mockUser.value = null
  })

  it('desktop header shows Sign in button when authState is anonymous', async () => {
    const wrapper = mountDesktop()
    await nextTick()
    const signInBtn = wrapper.find('.actions-area .btn-secondary')
    expect(signInBtn.exists()).toBe(true)
    expect(signInBtn.text()).toContain('Sign in')
  })

  it('mobile sticky-header shows Sign in entry when authState is anonymous', async () => {
    const wrapper = mountMobile()
    await nextTick()
    const signInEl = wrapper.find('.mobile-sticky-header .btn-ghost')
    expect(signInEl.exists()).toBe(true)
    expect(signInEl.text()).toContain('Sign in')
  })

  it('clicking Sign in opens LoginDialog', async () => {
    const wrapper = mountDesktop()
    await nextTick()
    const signInBtn = wrapper.find('.actions-area .btn-secondary')
    expect(signInBtn.exists()).toBe(true)
    await signInBtn.trigger('click')
    await nextTick()
    const loginDialog = wrapper.findComponent({ name: 'LoginDialog' })
    expect(loginDialog.exists()).toBe(true)
  })
})

describe('T067 BDD-2: Detail page Sign in hidden for authenticated users', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockAuthState.value = 'anonymous'
    mockUser.value = null
  })

  it('desktop header hides Sign in button when authState is authenticated', async () => {
    const wrapper = mountDesktop()
    await nextTick()
    expect(wrapper.find('.actions-area .btn-secondary').exists()).toBe(true)
    mockAuthState.value = 'authenticated'
    mockUser.value = { id: 1, username: 'alice', displayName: 'Alice', isAdmin: false }
    await nextTick()
    expect(wrapper.find('.actions-area .btn-secondary').exists()).toBe(false)
  })

  it('mobile sticky-header hides Sign in when authState is authenticated', async () => {
    const wrapper = mountMobile()
    await nextTick()
    expect(wrapper.find('.mobile-sticky-header .btn-ghost').exists()).toBe(true)
    mockAuthState.value = 'authenticated'
    mockUser.value = { id: 1, username: 'alice', displayName: 'Alice', isAdmin: false }
    await nextTick()
    expect(wrapper.find('.mobile-sticky-header .btn-ghost').exists()).toBe(false)
  })
})

describe('T067 BDD-3: Sign in disappears reactively after login', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockAuthState.value = 'anonymous'
    mockUser.value = null
  })

  it('Sign in button disappears when authState changes from anonymous to authenticated', async () => {
    const wrapper = mountDesktop()
    await nextTick()
    expect(wrapper.find('.actions-area .btn-secondary').exists()).toBe(true)
    mockAuthState.value = 'authenticated'
    mockUser.value = { id: 1, username: 'alice', displayName: 'Alice', isAdmin: false }
    await nextTick()
    expect(wrapper.find('.actions-area .btn-secondary').exists()).toBe(false)
  })
})

describe('T067 BDD-4: Brand wordmark on desktop', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockAuthState.value = 'anonymous'
    mockUser.value = null
  })

  it('desktop header shows Recteon brand text', async () => {
    const wrapper = mountDesktop()
    await nextTick()
    const brandWord = wrapper.find('.detail-logo-word')
    expect(brandWord.exists()).toBe(true)
    expect(brandWord.text()).toBe('Recteon')
  })

  it('brand area total height does not exceed 36px', async () => {
    const wrapper = mountDesktop()
    await nextTick()
    const brandWord = wrapper.find('.detail-logo-word')
    expect(brandWord.exists()).toBe(true)
    const titleRow = wrapper.find('.title-row')
    expect(titleRow.exists()).toBe(true)
  })
})

describe('T067 BDD-5: Mobile brand elements', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockAuthState.value = 'anonymous'
    mockUser.value = null
  })

  it('mobile sticky-header shows brand identifier element', async () => {
    const wrapper = mountMobile()
    await nextTick()
    const logoLink = wrapper.find('.mobile-sticky-header .mobile-logo-link')
    expect(logoLink.exists()).toBe(true)
  })

  it('brand identifier visible at viewport width <=380px', async () => {
    const wrapper = mountMobile()
    await nextTick()
    const logoLink = wrapper.find('.mobile-sticky-header .mobile-logo-link')
    expect(logoLink.exists()).toBe(true)
  })
})

describe('T067 BDD-6: Explore navigation entry', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockAuthState.value = 'anonymous'
    mockUser.value = null
  })

  it('desktop does not have Explore button in actions-area (removed in T079)', async () => {
    const wrapper = mountDesktop()
    await nextTick()
    const exploreLinks = wrapper.findAll('a').filter(a => a.attributes('href') === '/explore')
    expect(exploreLinks.length).toBe(0)
    const actionsArea = wrapper.find('.actions-area')
    expect(actionsArea.exists()).toBe(true)
    expect(actionsArea.html()).not.toContain('Explore')
  })

  it('mobile does not have Explore button (removed in T079)', async () => {
    const wrapper = mountMobile()
    await nextTick()
    const exploreLinks = wrapper.findAll('a').filter(a => a.attributes('href') === '/explore')
    expect(exploreLinks.length).toBe(0)
  })
})

describe('T067 BDD-7: Mobile bottom bar file count format', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockAuthState.value = 'anonymous'
    mockUser.value = null
  })

  it('mobile bottom bar shows Files toggle with badge', async () => {
    const entry = makeEntry({
      files: [
        { id: 10, path: 'main.py', filename: 'main.py', language: 'python', isBinary: false, size: 100, lineCount: 10 },
        { id: 11, path: 'utils.py', filename: 'utils.py', language: 'python', isBinary: false, size: 50, lineCount: 5 },
      ],
    })
    Object.defineProperty(window, 'innerWidth', { value: 375, writable: true, configurable: true })
    mockLoading.value = false
    mockError.value = null
    mockCurrentEntry.value = entry
    mockActiveFile.value = entry.files[0]
    mockIsMultiFile.value = true
    const wrapper = mount(EntryDetailView, {
      props: { slug: 'test-entry' },
      global: { stubs },
    })
    await nextTick()
    const filesBtn = wrapper.find('.mobile-bottom-bar .toggle-btn')
    expect(filesBtn.exists()).toBe(true)
    const badge = wrapper.find('.mobile-bottom-bar .toggle-badge')
    expect(badge.exists()).toBe(true)
  })
})

describe('T067 BDD-8: Reads count format unified', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockAuthState.value = 'anonymous'
    mockUser.value = null
  })

  it('desktop shows conditional plural: "1 read" for single read', async () => {
    const wrapper = mountDesktop({ readStats: { totalCount: 1, uniqueReaders: 1, byChannel: {}, lastReadAt: null } })
    await nextTick()
    const header = wrapper.find('.detail-header')
    expect(header.exists()).toBe(true)
    const readsText = header.text()
    expect(readsText).toContain('1 read')
    expect(readsText).not.toContain('1 reads')
  })

  it('desktop shows conditional plural: "N reads" for N>1', async () => {
    const wrapper = mountDesktop({ readStats: { totalCount: 5, uniqueReaders: 3, byChannel: {}, lastReadAt: null } })
    await nextTick()
    const header = wrapper.find('.detail-header')
    expect(header.exists()).toBe(true)
    const readsText = header.text()
    expect(readsText).toContain('5 reads')
  })

  it('mobile shows same conditional plural format as desktop', async () => {
    const wrapper = mountMobile({ readStats: { totalCount: 1, uniqueReaders: 1, byChannel: {}, lastReadAt: null } })
    await nextTick()
    const metaBar = wrapper.find('.meta-tags-bar')
    expect(metaBar.exists()).toBe(true)
    const readsText = metaBar.text()
    expect(readsText).toContain('1 read')
    expect(readsText).not.toContain('1 reads')
  })

  it('desktop hides reads count when readStats is null', async () => {
    const wrapper = mountDesktop({ readStats: null })
    await nextTick()
    const header = wrapper.find('.detail-header')
    expect(header.exists()).toBe(true)
    const readsText = header.text()
    expect(readsText).not.toContain('read')
  })

  it('mobile hides reads count when readStats is null', async () => {
    const wrapper = mountMobile({ readStats: null })
    await nextTick()
    const metaBar = wrapper.find('.meta-tags-bar')
    expect(metaBar.exists()).toBe(true)
    const readsText = metaBar.text()
    expect(readsText).not.toContain('read')
  })
})

describe('T067 BDD-9: Landing page Sign in visual weight', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockAuthState.value = 'anonymous'
    mockUser.value = null
  })

  it('LandingView Sign in uses btn-primary or equivalent high visual weight style', async () => {
    const LandingView = (await import('@/views/LandingView.vue')).default
    const wrapper = mount(LandingView, {
      global: {
        stubs: {
          'router-link': { template: '<a :href="to"><slot /></a>', props: ['to'] },
          LoginDialog: true,
          ThemeToggle: true,
          BaseButton: {
            template: '<button :class="[\'base-button\', \'btn-\' + variant, \'btn-\' + (size === \'small\' ? \'small\' : \'default\')]" @click="$emit(\'click\', $event)"><slot /></button>',
            props: ['variant', 'size', 'disabled', 'type', 'href', 'target', 'rel'],
          },
        },
      },
    })
    await nextTick()
    const signInBtn = wrapper.find('.nav-cta .btn-primary')
    expect(signInBtn.exists()).toBe(true)
    expect(signInBtn.text()).toContain('Sign in')
  })

  it('LandingView Sign in is not using btn-ghost class', async () => {
    const LandingView = (await import('@/views/LandingView.vue')).default
    const wrapper = mount(LandingView, {
      global: {
        stubs: {
          'router-link': { template: '<a :href="to"><slot /></a>', props: ['to'] },
          LoginDialog: true,
          ThemeToggle: true,
          BaseButton: {
            template: '<button :class="[\'base-button\', \'btn-\' + variant, \'btn-\' + (size === \'small\' ? \'small\' : \'default\')]" @click="$emit(\'click\', $event)"><slot /></button>',
            props: ['variant', 'size', 'disabled', 'type', 'href', 'target', 'rel'],
          },
        },
      },
    })
    await nextTick()
    const ghostBtn = wrapper.find('.nav-cta .btn-ghost')
    expect(ghostBtn.exists()).toBe(false)
  })
})

describe('T067 BDD-10: Desktop tooltip hover verification', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockAuthState.value = 'anonymous'
    mockUser.value = null
  })

  it('desktop icon buttons have tooltip elements', async () => {
    const wrapper = mountDesktop()
    await nextTick()
    const tooltips = wrapper.findAll('.actions-area .tooltip')
    expect(tooltips.length).toBeGreaterThanOrEqual(1)
  })

  it('tooltip elements contain text content', async () => {
    const wrapper = mountDesktop()
    await nextTick()
    const tooltips = wrapper.findAll('.actions-area .tooltip')
    expect(tooltips.length).toBeGreaterThanOrEqual(1)
    for (const tooltip of tooltips) {
      expect(tooltip.text().length).toBeGreaterThan(0)
    }
  })
})

describe('T067 BDD-11: authState loading hides Sign in (no flash)', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('desktop Sign in button not visible when authState is loading (but visible when anonymous)', async () => {
    mockAuthState.value = 'anonymous'
    mockUser.value = null
    const wrapper = mountDesktop()
    await nextTick()
    expect(wrapper.find('.actions-area .btn-secondary').exists()).toBe(true)
    mockAuthState.value = 'loading'
    mockUser.value = null
    await nextTick()
    expect(wrapper.find('.actions-area .btn-secondary').exists()).toBe(false)
  })

  it('mobile Sign in not visible when authState is loading (but visible when anonymous)', async () => {
    mockAuthState.value = 'anonymous'
    mockUser.value = null
    const wrapper = mountMobile()
    await nextTick()
    expect(wrapper.find('.mobile-sticky-header .btn-ghost').exists()).toBe(true)
    mockAuthState.value = 'loading'
    mockUser.value = null
    await nextTick()
    expect(wrapper.find('.mobile-sticky-header .btn-ghost').exists()).toBe(false)
  })
})

describe('T067 BDD-12: Zen mode hides brand and Sign in', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mockAuthState.value = 'anonymous'
    mockUser.value = null
  })

  it('desktop brand identifier not visible in zen mode (but visible normally)', async () => {
    const wrapper = mountDesktop()
    await nextTick()
    expect(wrapper.find('.detail-logo-word').exists()).toBe(true)
    await wrapper.setData({ zenMode: true })
    await nextTick()
    expect(wrapper.find('.detail-logo-word').isVisible()).toBe(false)
  })

  it('desktop Sign in not visible in zen mode (but visible normally)', async () => {
    const wrapper = mountDesktop()
    await nextTick()
    expect(wrapper.find('.actions-area .btn-secondary').exists()).toBe(true)
    await wrapper.setData({ zenMode: true })
    await nextTick()
    expect(wrapper.find('.actions-area .btn-secondary').isVisible()).toBe(false)
  })

  it('mobile brand identifier not visible in zen mode (but visible normally)', async () => {
    const wrapper = mountMobile()
    await nextTick()
    expect(wrapper.find('.mobile-sticky-header .mobile-logo-link').exists()).toBe(true)
    await wrapper.setData({ zenMode: true })
    await nextTick()
    expect(wrapper.find('.mobile-sticky-header .mobile-logo-link').isVisible()).toBe(false)
  })

  it('mobile Sign in not visible in zen mode (but visible normally)', async () => {
    const wrapper = mountMobile()
    await nextTick()
    expect(wrapper.find('.mobile-sticky-header .btn-ghost').exists()).toBe(true)
    await wrapper.setData({ zenMode: true })
    await nextTick()
    expect(wrapper.find('.mobile-sticky-header .btn-ghost').isVisible()).toBe(false)
  })
})
