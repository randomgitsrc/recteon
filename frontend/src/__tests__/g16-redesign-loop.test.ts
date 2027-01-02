// @contract: G16-C5
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useShareStore } from '@/stores/share'
import ShareDialogContent from '@/components/ShareDialogContent.vue'
import ApiKeySettingsTab from '@/components/settings/ApiKeySettingsTab.vue'
import CodeViewer from '@/components/CodeViewer.vue'
import ImageViewer from '@/components/ImageViewer.vue'
import ThreadSidebar from '@/components/ThreadSidebar.vue'
import type { EntryThread, ThreadListResponse } from '@/types'

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock('@/composables/useShiki', () => ({
  useShiki: () => ({
    highlight: async (code: string) => {
      const lines = code.split('\n')
      const nums = lines.map((_, i) => `<span class="line-number">${i + 1}</span>`).join('')
      const body = lines.map((l) => `<span class="line">${l}</span>`).join('\n')
      return `<div class="code-wrapper"><div class="line-numbers">${nums}</div><pre><code>${body}</code></pre></div>`
    },
  }),
}))

function makeThread(overrides: Partial<EntryThread> = {}): EntryThread {
  return {
    id: 42,
    entry_id: 100,
    audience_generation: 1,
    target_version: 2,
    anchor_type: 'text_line_range',
    file_path: 'app.ts',
    file_sha256: 'abc123',
    anchor: { start_line: 2, end_line: 4 },
    anchor_state: 'unchanged',
    status: 'open',
    created_by: 1,
    author: 'alice',
    created_by_auth_type: 'session',
    created_at: '2027-01-01T00:00:00Z',
    updated_at: '2027-01-01T00:00:00Z',
    resolved_at: null,
    resolved_by: null,
    resolved_by_author: null,
    latest_event_id: 1,
    event_count: 1,
    events: [
      {
        id: 1,
        thread_id: 42,
        event_type: 'comment',
        body: 'Check lines 2-4',
        body_safe: 'Check lines 2-4',
        content_trust: 'untrusted_user_content',
        created_by: 1,
        author: 'alice',
        created_by_auth_type: 'session',
        created_at: '2027-01-01T00:00:00Z',
        referenced_version: 2,
        attachment_ref: null,
        attachment_mode: null,
      },
    ],
    ...overrides,
  }
}

describe('G16 UX Redesign & Closed-Loop Wiring', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('ShareDialogContent creates pinned-version share links and shows Pinned vN badge', async () => {
    const shareStore = useShareStore()
    vi.spyOn(shareStore, 'fetchShares').mockResolvedValue()
    shareStore.shares = [
      {
        id: 1,
        tokenPrefix: 'abc123',
        expiresAt: '2027-02-01T00:00:00Z',
        maxViews: null,
        viewCount: 0,
        createdBy: 1,
        createdAt: '2027-01-01T00:00:00Z',
        revokedAt: null,
        pinned_version: 2,
      },
    ]
    const createSpy = vi.spyOn(shareStore, 'createShare').mockResolvedValue({
      id: 2,
      tokenPrefix: 'def456',
      shareUrl: 'https://hub.recteon.com/s/def456_full_token',
      expiresAt: '2027-02-01T00:00:00Z',
      maxViews: null,
      viewCount: 0,
      createdAt: '2027-01-01T00:00:00Z',
      pinned_version: 2,
    })

    const wrapper = mount(ShareDialogContent, {
      props: {
        entrySlug: 'demo-entry',
        currentVersion: 2,
        isHistorical: true,
        canManageLinks: true,
        isPublic: false,
      },
    })
    await flushPromises()

    // Pinned badge renders on existing pinned share row
    expect(wrapper.get('[data-testid="share-pinned-badge-1"]').text()).toBe('Pinned v2')

    // Switch to create view -> defaults to pinned when isHistorical=true
    await wrapper.get('.create-new-link-btn').trigger('click')
    expect(wrapper.find('[data-testid="share-version-scope"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="share-version-pinned"]').classes()).toContain('active')

    await wrapper.get('.create-link-btn').trigger('click')
    await flushPromises()
    expect(createSpy).toHaveBeenCalledWith('demo-entry', '7d', undefined, 2)
  })

  it('ApiKeySettingsTab supports 3-tier Access Level presets and renders scope badge', async () => {
    const authStore = useAuthStore()
    authStore.initializing = false
    authStore.user = { id: 1, username: 'alice', displayName: 'Alice', isActive: true, isAdmin: false, createdAt: '2027-01-01T00:00:00Z' }

    vi.spyOn(api, 'listApiKeys').mockResolvedValue([
      {
        id: 7,
        name: 'reviewer-bot',
        keyPrefix: 'rc_live_1234',
        scopes: ['read', 'comment'],
        createdAt: '2027-01-01T00:00:00Z',
        lastUsedAt: null,
        expiresAt: null,
      },
    ])
    vi.spyOn(api, 'listTeams').mockResolvedValue({ owned: [], joined: [] })
    const createSpy = vi.spyOn(api, 'createApiKey').mockResolvedValue({
      id: 8,
      name: 'ci-reviewer',
      key: 'rc_live_secret_token',
      keyPrefix: 'rc_live_secr',
      createdAt: '2027-01-01T00:00:00Z',
      expiresAt: null,
    })

    const wrapper = mount(ApiKeySettingsTab, {
      global: {
        stubs: { Teleport: true },
      },
    })
    await flushPromises()

    // Existing key shows human-readable scope badge
    expect(wrapper.get('[data-testid="api-key-scopes-7"]').text()).toContain('read + comment')

    // Open Create Key dialog and choose Read + Comment preset
    await wrapper.get('.page-title-bar button').trigger('click')
    await wrapper.get('#key-name').setValue('ci-reviewer')
    await wrapper.get('[data-testid="apikey-scope-preset"]').setValue('read_comment')
    await wrapper.get('.dialog-actions .btn-primary').trigger('click')
    await flushPromises()

    expect(createSpy).toHaveBeenCalledWith(
      'ci-reviewer',
      undefined,
      expect.objectContaining({ scopes: ['read', 'comment'] }),
    )
  })

  it('CodeViewer emits select-line-range on single click and Shift+click, and highlights target lines', async () => {
    const wrapper = mount(CodeViewer, {
      props: {
        content: 'line 1\nline 2\nline 3\nline 4\nline 5',
        language: 'typescript',
        filename: 'app.ts',
        wrap: false,
        canWrap: true,
        annotatable: true,
        highlightedLines: { start: 2, end: 4 },
      },
    })
    await flushPromises()

    const lineNumbers = wrapper.findAll('.line-number')
    expect(lineNumbers.length).toBeGreaterThanOrEqual(5)

    // Highlight classes applied to lines 2..4
    expect(lineNumbers[1].classes()).toContain('line-number-highlighted')
    expect(lineNumbers[3].classes()).toContain('line-number-highlighted')
    expect(lineNumbers[0].classes()).not.toContain('line-number-highlighted')

    // Single click line 2 -> (2, 2); Shift+click line 5 -> (2, 5)
    await lineNumbers[1].trigger('click')
    await lineNumbers[4].trigger('click', { shiftKey: true })
    expect(wrapper.emitted('select-line-range')).toEqual([
      [2, 2],
      [2, 5],
    ])
  })

  it('ImageViewer forwards version & shareToken and renders image_rect highlight overlay', async () => {
    const getFileSpy = vi.spyOn(api, 'getFileAsBase64').mockResolvedValue('data:image/png;base64,iVBORw0KGgo=')

    const wrapper = mount(ImageViewer, {
      props: {
        slug: 'demo-entry',
        fileId: 55,
        filename: 'screen.png',
        size: 1024,
        version: 2,
        shareToken: 'tok_xyz',
        highlightedRect: { x: 0.1, y: 0.2, w: 0.5, h: 0.4 },
      },
    })
    await flushPromises()

    expect(getFileSpy).toHaveBeenCalledWith('demo-entry', 55, {
      version: 2,
      shareToken: 'tok_xyz',
    })

    const rectOverlay = wrapper.get('[data-testid="image-rect-highlight"]')
    expect(rectOverlay.attributes('style')).toContain('left: 10%')
    expect(rectOverlay.attributes('style')).toContain('top: 20%')
    expect(rectOverlay.attributes('style')).toContain('width: 50%')
    expect(rectOverlay.attributes('style')).toContain('height: 40%')
  })

  it('ThreadSidebar emits focus-thread on 定位 click and pre-fills composer from presetAnchor', async () => {
    const thread = makeThread()
    const listResp: ThreadListResponse = {
      entry_uid: 'ent_123',
      slug: 'demo-entry',
      head_version: 3,
      audience_generation: 1,
      cursor: null,
      next_cursor: 'g1:e1',
      has_more: false,
      items: [thread],
      events: thread.events ?? [],
    }
    vi.spyOn(api, 'listThreads').mockResolvedValue(listResp)

    const wrapper = mount(ThreadSidebar, {
      props: {
        open: true,
        slug: 'demo-entry',
        headVersion: 3,
        resolvedVersion: 2,
        filePaths: ['app.ts'],
        activeFilePath: 'app.ts',
        composerPreset: {
          nonce: 1,
          anchorType: 'text_line_range',
          filePath: 'app.ts',
          startLine: 10,
          endLine: 15,
        },
      },
    })
    await flushPromises()

    // Preset opens composer and pre-fills line range
    expect(wrapper.find('[data-testid="thread-composer"]').exists()).toBe(true)
    expect((wrapper.get('[data-testid="anchor-start-line"]').element as HTMLInputElement).value).toBe('10')
    expect((wrapper.get('[data-testid="anchor-end-line"]').element as HTMLInputElement).value).toBe('15')

    // Clicking 定位 emits focus-thread with the thread object
    await wrapper.get('[data-testid="focus-thread-42"]').trigger('click')
    expect(wrapper.emitted('focus-thread')).toEqual([[thread]])
  })
})
