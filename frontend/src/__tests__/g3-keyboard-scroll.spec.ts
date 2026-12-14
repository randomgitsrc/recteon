// contract: G3-C3
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { defineComponent, ref, nextTick, h } from 'vue'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { useKeyboardScroll } from '@/composables/useKeyboardScroll'

function makeScrollableHost(opts?: {
  clientHeight?: number
  scrollHeight?: number
  clientWidth?: number
  scrollWidth?: number
  withOverflowingPre?: boolean
}) {
  const clientHeight = opts?.clientHeight ?? 600
  const scrollHeight = opts?.scrollHeight ?? 3000
  const clientWidth = opts?.clientWidth ?? 800
  const scrollWidth = opts?.scrollWidth ?? 800

  const Comp = defineComponent({
    setup() {
      const containerRef = ref<HTMLElement | null>(null)
      useKeyboardScroll(containerRef)
      return { containerRef }
    },
    render() {
      return h('div', { class: 'wrapper' }, [
        h('button', { class: 'toolbar-btn', type: 'button' }, 'Toolbar'),
        h(
          'main',
          { ref: 'containerRef', class: 'content-area', tabindex: '-1' },
          opts?.withOverflowingPre
            ? [h('pre', { class: 'code-block' }, 'const x = "very long line";')]
            : [h('p', 'content')],
        ),
      ])
    },
  })

  const wrapper = mount(Comp, { attachTo: document.body })
  const container = wrapper.find('.content-area').element as HTMLElement

  Object.defineProperty(container, 'clientHeight', { value: clientHeight, configurable: true })
  Object.defineProperty(container, 'scrollHeight', { value: scrollHeight, configurable: true })
  Object.defineProperty(container, 'clientWidth', { value: clientWidth, configurable: true })
  Object.defineProperty(container, 'scrollWidth', { value: scrollWidth, configurable: true })
  container.scrollTop = 0
  container.scrollLeft = 0

  if (opts?.withOverflowingPre) {
    const pre = wrapper.find('pre.code-block').element as HTMLElement
    Object.defineProperty(pre, 'clientWidth', { value: 400, configurable: true })
    Object.defineProperty(pre, 'scrollWidth', { value: 1200, configurable: true })
    pre.scrollLeft = 0
  }

  return { wrapper, container }
}

function dispatchKey(key: string, init: KeyboardEventInit = {}, target: EventTarget = window) {
  const evt = new KeyboardEvent('keydown', {
    key,
    bubbles: true,
    cancelable: true,
    ...init,
  })
  target.dispatchEvent(evt)
  return evt
}

describe('useKeyboardScroll — G3-C3 vertical & horizontal scrolling', () => {
  afterEach(() => {
    document.body.innerHTML = ''
    vi.restoreAllMocks()
  })

  it('scrolls container on PageDown, PageUp, ArrowDown, ArrowUp, Space, Shift+Space, Home, End when focus is on document.body', () => {
    const { wrapper, container } = makeScrollableHost({ clientHeight: 600, scrollHeight: 3000 })
    ;(document.activeElement as HTMLElement | null)?.blur?.()

    const e1 = dispatchKey('ArrowDown')
    expect(e1.defaultPrevented).toBe(true)
    expect(container.scrollTop).toBe(60)

    const e2 = dispatchKey('ArrowUp')
    expect(e2.defaultPrevented).toBe(true)
    expect(container.scrollTop).toBe(0)

    const e3 = dispatchKey('PageDown')
    expect(e3.defaultPrevented).toBe(true)
    expect(container.scrollTop).toBe(510) // Math.round(600 * 0.85)

    const e4 = dispatchKey('PageUp')
    expect(e4.defaultPrevented).toBe(true)
    expect(container.scrollTop).toBe(0)

    const e5 = dispatchKey(' ')
    expect(e5.defaultPrevented).toBe(true)
    expect(container.scrollTop).toBe(510)

    const e6 = dispatchKey(' ', { shiftKey: true })
    expect(e6.defaultPrevented).toBe(true)
    expect(container.scrollTop).toBe(0)

    const e7 = dispatchKey('End')
    expect(e7.defaultPrevented).toBe(true)
    expect(container.scrollTop).toBe(3000)

    const e8 = dispatchKey('Home')
    expect(e8.defaultPrevented).toBe(true)
    expect(container.scrollTop).toBe(0)

    wrapper.unmount()
  })

  it('scrolls container even when focus is on a toolbar button', () => {
    const { wrapper, container } = makeScrollableHost({ clientHeight: 500, scrollHeight: 2000 })
    const btn = wrapper.find('.toolbar-btn').element as HTMLButtonElement
    btn.focus()
    expect(document.activeElement).toBe(btn)

    const e1 = dispatchKey('PageDown', {}, btn)
    expect(e1.defaultPrevented).toBe(true)
    expect(container.scrollTop).toBe(425)

    const e2 = dispatchKey('ArrowDown', {}, btn)
    expect(e2.defaultPrevented).toBe(true)
    expect(container.scrollTop).toBe(485)

    wrapper.unmount()
  })

  it('ignores keys when focus is inside <input>, <textarea>, contenteditable, or <iframe>', () => {
    const { wrapper, container } = makeScrollableHost()

    const input = document.createElement('input')
    const textarea = document.createElement('textarea')
    const editable = document.createElement('div')
    editable.setAttribute('contenteditable', 'true')
    editable.tabIndex = 0
    const iframe = document.createElement('iframe')
    iframe.tabIndex = 0
    document.body.append(input, textarea, editable, iframe)

    for (const el of [input, textarea, editable, iframe]) {
      el.focus()
      const evt = dispatchKey('PageDown', {}, el)
      expect(evt.defaultPrevented).toBe(false)
      expect(container.scrollTop).toBe(0)
    }

    wrapper.unmount()
  })

  it('ignores keys when modifier keys are held (except Shift+Space) or event is already defaultPrevented', () => {
    const { wrapper, container } = makeScrollableHost()

    for (const init of [
      { ctrlKey: true },
      { metaKey: true },
      { altKey: true },
      { shiftKey: true },
    ]) {
      const evt = dispatchKey('ArrowDown', init)
      expect(evt.defaultPrevented).toBe(false)
      expect(container.scrollTop).toBe(0)
    }

    const prePrevented = new KeyboardEvent('keydown', {
      key: 'PageDown',
      bubbles: true,
      cancelable: true,
    })
    prePrevented.preventDefault()
    window.dispatchEvent(prePrevented)
    expect(container.scrollTop).toBe(0)

    wrapper.unmount()
  })

  it('ignores keys when a modal ([role="dialog"]) is open', () => {
    const { wrapper, container } = makeScrollableHost()

    const modal = document.createElement('div')
    modal.setAttribute('role', 'dialog')
    modal.setAttribute('aria-modal', 'true')
    document.body.appendChild(modal)

    const evt = dispatchKey('PageDown')
    expect(evt.defaultPrevented).toBe(false)
    expect(container.scrollTop).toBe(0)

    modal.remove()
    const evtAfter = dispatchKey('PageDown')
    expect(evtAfter.defaultPrevented).toBe(true)
    expect(container.scrollTop).toBeGreaterThan(0)

    wrapper.unmount()
  })

  it('scrolls horizontally overflowing <pre> code blocks on ArrowRight and ArrowLeft', () => {
    const { wrapper } = makeScrollableHost({ withOverflowingPre: true })
    const pre = wrapper.find('pre.code-block').element as HTMLElement

    const eRight = dispatchKey('ArrowRight')
    expect(eRight.defaultPrevented).toBe(true)
    expect(pre.scrollLeft).toBe(60)

    const eRight2 = dispatchKey('ArrowRight')
    expect(eRight2.defaultPrevented).toBe(true)
    expect(pre.scrollLeft).toBe(120)

    const eLeft = dispatchKey('ArrowLeft')
    expect(eLeft.defaultPrevented).toBe(true)
    expect(pre.scrollLeft).toBe(60)

    wrapper.unmount()
  })

  it('does not preventDefault on ArrowRight/ArrowLeft when nothing overflows horizontally', () => {
    const { wrapper } = makeScrollableHost({ withOverflowingPre: false })

    const eRight = dispatchKey('ArrowRight')
    expect(eRight.defaultPrevented).toBe(false)

    wrapper.unmount()
  })

  it('removes window keydown listener on unmount', () => {
    const { wrapper, container } = makeScrollableHost()
    wrapper.unmount()

    const evt = dispatchKey('PageDown')
    expect(evt.defaultPrevented).toBe(false)
    expect(container.scrollTop).toBe(0)
  })
})

describe('EntryListView — G3-C3 scroll position preservation & restoration', () => {
  const mockEntries = ref([
    {
      id: 1,
      slug: 'entry-1',
      summary: 'First Entry',
      isPublic: true,
      ownerId: 1,
      ownerUsername: 'alice',
      tags: [],
      status: 'active',
      createdAt: '2026-01-01T00:00:00Z',
      updatedAt: '2026-01-01T00:00:00Z',
      expiresAt: null,
      files: [],
      fileCount: 1,
      starCount: 0,
      isStarred: false,
      teamId: null,
      teamSlug: null,
      teamName: null,
    },
  ])
  const mockLoading = ref(false)

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('__APP_VERSION__', '0.0.0-test')
    sessionStorage.clear()
    window.history.replaceState({}, '', '/explore?q=scrolltest')
  })

  afterEach(() => {
    sessionStorage.clear()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('saves scroll position on unmount and restores it on remount for the same route/filter', async () => {
    vi.resetModules()
    vi.doMock('vue-router', () => ({
      useRouter: () => ({ push: vi.fn() }),
      onBeforeRouteUpdate: vi.fn(),
    }))
    vi.doMock('@/stores/entryList', () => ({
      useEntryListStore: () => ({
        entries: mockEntries,
        loading: mockLoading,
        error: ref(null),
        total: ref(1),
        perPage: ref(20),
        ownerFound: ref(null),
        loadEntries: vi.fn(),
        deleteEntry: vi.fn(),
        setVisibility: vi.fn(),
      }),
    }))
    vi.doMock('@/stores/auth', () => ({
      useAuthStore: () => ({
        user: ref(null),
        authState: ref('anonymous'),
        isOwner: () => false,
        logout: vi.fn(),
      }),
    }))
    vi.doMock('@/stores/team', () => ({
      useTeamStore: () => ({
        owned: ref([]),
        joined: ref([]),
        teamsLoaded: ref(true),
        error: ref(null),
        loadMyTeams: vi.fn(),
        isMemberOf: () => false,
      }),
    }))
    vi.doMock('@/composables/useToast', () => ({
      useToast: () => ({ show: vi.fn(), success: vi.fn(), error: vi.fn() }),
    }))

    const { default: EntryListView } = await import('@/views/EntryListView.vue')

    const stubs = {
      'router-link': true,
      SearchInput: true,
      EntryListRow: true,
      EntryCard: true,
      EmptyState: true,
      AuthButton: true,
      UserMenu: true,
      ThemeToggle: true,
      Pagination: true,
      LoginDialog: true,
      ConfirmDialog: true,
      BannerBar: true,
      FilterChip: true,
    }

    // 1. Mount list view, simulate scrolling down, then unmount (navigate to detail)
    const scrollToSpy = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
    Object.defineProperty(window, 'scrollY', { value: 640, writable: true, configurable: true })

    const wrapper1 = mount(EntryListView, { global: { stubs } })
    wrapper1.unmount()

    expect(sessionStorage.getItem('recteon:entry-list-scroll:/explore?q=scrolltest')).toBe('640')

    // 2. Simulate returning to /explore?q=scrolltest with scrollY reset to 0
    Object.defineProperty(window, 'scrollY', { value: 0, writable: true, configurable: true })
    const wrapper2 = mount(EntryListView, { global: { stubs } })
    await nextTick()
    await nextTick()

    expect(scrollToSpy).toHaveBeenCalledWith({ top: 640, behavior: 'auto' })
    wrapper2.unmount()
  })
})

describe('MermaidRenderer — G3-C3 no native alert(), uses useToast', () => {
  it('source contains zero native alert( calls and uses useToast', () => {
    const filePath = resolve(__dirname, '../components/renderers/MermaidRenderer.vue')
    const source = readFileSync(filePath, 'utf-8')
    expect(source).not.toMatch(/\b(?:window\.)?alert\s*\(/)
    expect(source).toContain('useToast')
    expect(source).toContain("toast.error('Failed to download PNG image')")
  })

  it('shows toast error instead of window.alert when downloadPng fails', async () => {
    vi.resetModules()
    const errorSpy = vi.fn()
    const alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {})
    const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})

    vi.doMock('@/composables/useToast', () => ({
      useToast: () => ({ show: vi.fn(), success: vi.fn(), error: errorSpy }),
    }))
    vi.doMock('mermaid', () => ({
      default: {
        render: vi.fn().mockRejectedValue(new Error('export boom')),
      },
    }))
    vi.doMock('@/composables/useMermaid', () => ({
      useMermaid: () => ({
        render: vi.fn().mockResolvedValue('<svg viewBox="0 0 100 100"></svg>'),
      }),
    }))
    vi.doMock('@/composables/useDiagramViewer', () => ({
      useDiagramViewer: () => ({
        onWheel: vi.fn(),
        initPanZoom: vi.fn(),
        refreshPanZoom: vi.fn(),
        setupResizeObserver: vi.fn(),
        setupTouchListeners: vi.fn(),
        setupRefreshListener: vi.fn(),
        cleanup: vi.fn(),
      }),
      useModalPanZoom: () => ({
        onWheelModal: vi.fn(),
        zoomInModal: vi.fn(),
        zoomOutModal: vi.fn(),
        resetZoomModal: vi.fn(),
        initModalPanZoom: vi.fn(),
        destroyModalPanZoom: vi.fn(),
      }),
    }))

    const { default: MermaidRenderer } = await import('@/components/renderers/MermaidRenderer.vue')
    const wrapper = mount(MermaidRenderer, {
      props: { code: 'graph TD; A-->B;', theme: 'light' },
    })

    await (wrapper.vm as unknown as { downloadPng: () => Promise<void> }).downloadPng()

    expect(alertSpy).not.toHaveBeenCalled()
    expect(errorSpy).toHaveBeenCalledWith('Failed to download PNG image')

    consoleErrorSpy.mockRestore()
    alertSpy.mockRestore()
    wrapper.unmount()
  })
})
