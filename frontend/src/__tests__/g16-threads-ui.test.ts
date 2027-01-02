// @contract: G16-C5
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { api } from '@/api/client'
import ThreadSidebar from '@/components/ThreadSidebar.vue'
import VersionBar from '@/components/VersionBar.vue'
import type { EntryThread, ThreadEvent, ThreadListResponse, ThreadMutationResponse } from '@/types'

function makeEvent(overrides: Partial<ThreadEvent> = {}): ThreadEvent {
  return {
    id: 1,
    thread_id: 10,
    event_type: 'comment',
    body: 'Initial comment',
    body_safe: 'Initial comment',
    content_trust: 'untrusted_user_content',
    created_by: 1,
    author: 'alice',
    created_by_auth_type: 'session',
    created_at: '2027-01-01T00:00:00Z',
    referenced_version: 2,
    attachment_ref: null,
    attachment_mode: null,
    ...overrides,
  }
}

function makeThread(overrides: Partial<EntryThread> = {}): EntryThread {
  return {
    id: 10,
    entry_id: 100,
    audience_generation: 1,
    target_version: 2,
    anchor_type: 'text_line_range',
    file_path: 'README.md',
    file_sha256: 'abc123',
    anchor: { start_line: 3, end_line: 5 },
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
    events: [makeEvent()],
    ...overrides,
  }
}

function makeListResponse(items: EntryThread[], nextCursor = 'g1:e1'): ThreadListResponse {
  return {
    entry_uid: 'ent_123',
    slug: 'demo-entry',
    head_version: 3,
    audience_generation: 1,
    cursor: null,
    next_cursor: nextCursor,
    has_more: false,
    items,
    events: items.flatMap(t => t.events ?? []),
  }
}

function makeMutationResponse(thread: EntryThread, event: ThreadEvent): ThreadMutationResponse {
  return { thread, event, is_replayed: false }
}

describe('G16 Threads & Collaboration UI (T106)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('VersionBar renders 批注 button and emits toggle-threads', async () => {
    const wrapper = mount(VersionBar, {
      props: {
        slug: 'demo-entry',
        entryUid: 'ent_123',
        headVersion: 3,
        resolvedVersion: 3,
      },
    })

    const btn = wrapper.get('[data-testid="toggle-threads-btn"]')
    expect(btn.text()).toContain('批注')
    await btn.trigger('click')
    expect(wrapper.emitted('toggle-threads')).toHaveLength(1)
  })

  it('switches filter tabs (open, current version, resolved, all) and calls listThreads with expected params', async () => {
    const listSpy = vi.spyOn(api, 'listThreads').mockResolvedValue(makeListResponse([makeThread()]))

    const wrapper = mount(ThreadSidebar, {
      props: {
        open: true,
        slug: 'demo-entry',
        headVersion: 3,
        resolvedVersion: 2,
      },
    })
    await flushPromises()

    expect(listSpy).toHaveBeenLastCalledWith('demo-entry', {
      status: 'open',
      cursor: null,
      version: undefined,
      include_events: true,
    })

    await wrapper.get('[data-testid="thread-filter-current"]').trigger('click')
    await flushPromises()
    expect(listSpy).toHaveBeenLastCalledWith('demo-entry', {
      status: 'all',
      cursor: null,
      version: 2,
      include_events: true,
    })

    await wrapper.get('[data-testid="thread-filter-resolved"]').trigger('click')
    await flushPromises()
    expect(listSpy).toHaveBeenLastCalledWith('demo-entry', {
      status: 'resolved',
      cursor: null,
      version: undefined,
      include_events: true,
    })

    await wrapper.get('[data-testid="thread-filter-all"]').trigger('click')
    await flushPromises()
    expect(listSpy).toHaveBeenLastCalledWith('demo-entry', {
      status: 'all',
      cursor: null,
      version: undefined,
      include_events: true,
    })
  })

  it('renders anchor badges, staleness states, XSS-safe plain text, and link-only citation badge', async () => {
    const xssBody = '<img src=x onerror="alert(1)"><script>window.__xss=1</script>'
    const tUnchanged = makeThread({
      id: 1,
      anchor_type: 'entry',
      target_version: 2,
      anchor_state: 'unchanged',
      file_path: null,
      anchor: {},
      events: [
        makeEvent({
          id: 101,
          thread_id: 1,
          body: xssBody,
          body_safe: '&lt;img src=x onerror=&quot;alert(1)&quot;&gt;',
          attachment_ref: 'https://private.example.com/obs/shot.png',
          attachment_mode: 'link_only',
        }),
      ],
    })
    const tModified = makeThread({
      id: 2,
      anchor_type: 'file',
      target_version: 1,
      anchor_state: 'modified',
      events: [
        makeEvent({
          id: 102,
          thread_id: 2,
          body: 'Unsafe link test',
          attachment_ref: 'javascript:alert(1)',
          attachment_mode: 'link_only',
        }),
      ],
    })
    const tDeleted = makeThread({
      id: 3,
      anchor_type: 'image_rect',
      target_version: 1,
      anchor_state: 'deleted',
      file_path: 'old.png',
      anchor: { x: 0.1, y: 0.2, w: 0.3, h: 0.4 },
      events: [makeEvent({ id: 103, thread_id: 3, body: 'Deleted image' })],
    })

    vi.spyOn(api, 'listThreads').mockResolvedValue(makeListResponse([tUnchanged, tModified, tDeleted]))

    const wrapper = mount(ThreadSidebar, {
      props: { open: true, slug: 'demo-entry', headVersion: 3, resolvedVersion: 3 },
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="anchor-state-1"]').text()).toBe('未变更')
    expect(wrapper.get('[data-testid="anchor-state-2"]').text()).toBe('已修改')
    expect(wrapper.get('[data-testid="anchor-state-3"]').text()).toBe('已删除')
    expect(wrapper.get('[data-testid="target-version-1"]').text()).toBe('v2')

    // XSS safety: rendered strictly as text, no script/img element created
    const bodyEl = wrapper.get('[data-testid="event-body-101"]')
    expect(bodyEl.text()).toBe(xssBody)
    expect(bodyEl.find('script').exists()).toBe(false)
    expect(bodyEl.find('img').exists()).toBe(false)

    // Safe link-only attachment badge & href
    expect(wrapper.get('[data-testid="link-only-badge-101"]').text()).toBe('仅引用')
    expect(wrapper.get('[data-testid="attachment-link-101"]').attributes('href')).toBe(
      'https://private.example.com/obs/shot.png',
    )
    // Unsafe javascript: href is NOT rendered as anchor tag
    expect(wrapper.find('[data-testid="attachment-link-102"]').exists()).toBe(false)

    // View original emitted for modified/deleted anchors
    await wrapper.get('[data-testid="view-original-2"]').trigger('click')
    expect(wrapper.emitted('select-version')).toEqual([[1]])
  })

  it('creates text_line_range and image_rect threads via keyboard/numeric fallback', async () => {
    vi.spyOn(api, 'listThreads').mockResolvedValue(makeListResponse([]))
    const createSpy = vi
      .spyOn(api, 'createThread')
      .mockResolvedValue(makeMutationResponse(makeThread(), makeEvent()))

    const wrapper = mount(ThreadSidebar, {
      props: {
        open: true,
        slug: 'demo-entry',
        headVersion: 3,
        resolvedVersion: 2,
        filePaths: ['README.md', 'screen.png'],
      },
    })
    await flushPromises()

    // Create text_line_range thread
    await wrapper.get('[data-testid="new-thread-btn"]').trigger('click')
    await wrapper.get('[data-testid="anchor-type-select"]').setValue('text_line_range')
    await wrapper.get('[data-testid="anchor-file-path"]').setValue('README.md')
    await wrapper.get('[data-testid="anchor-start-line"]').setValue('4')
    await wrapper.get('[data-testid="anchor-end-line"]').setValue('8')
    await wrapper.get('[data-testid="anchor-quote"]').setValue('hello')
    await wrapper.get('[data-testid="thread-body-input"]').setValue('Check lines 4-8')
    await wrapper.get('[data-testid="thread-composer"]').trigger('submit')
    await flushPromises()

    expect(createSpy).toHaveBeenCalledTimes(1)
    expect(createSpy.mock.calls[0][0]).toBe('demo-entry')
    expect(createSpy.mock.calls[0][1]).toMatchObject({
      target_version: 2,
      anchor_type: 'text_line_range',
      file_path: 'README.md',
      anchor: { start_line: 4, end_line: 8, quote: 'hello' },
      body: 'Check lines 4-8',
    })

    // Create image_rect thread via numeric inputs + non-redaction notice on attachment_ref
    await wrapper.get('[data-testid="new-thread-btn"]').trigger('click')
    await wrapper.get('[data-testid="anchor-type-select"]').setValue('image_rect')
    await wrapper.get('[data-testid="anchor-file-path"]').setValue('screen.png')
    await wrapper.get('[data-testid="rect-input-x"]').setValue('0.2')
    await wrapper.get('[data-testid="rect-input-y"]').setValue('0.1')
    await wrapper.get('[data-testid="rect-input-w"]').setValue('0.5')
    await wrapper.get('[data-testid="rect-input-h"]').setValue('0.4')
    await wrapper.get('[data-testid="thread-attachment-ref-input"]').setValue('https://obs.example.com/1.png')
    expect(wrapper.get('[data-testid="non-redaction-notice"]').text()).toContain('不会自动脱敏')
    expect(wrapper.get('[data-testid="composer-link-only-badge"]').text()).toBe('仅引用')
    await wrapper.get('[data-testid="thread-body-input"]').setValue('Button alignment issue')
    await wrapper.get('[data-testid="thread-composer"]').trigger('submit')
    await flushPromises()

    expect(createSpy).toHaveBeenCalledTimes(2)
    expect(createSpy.mock.calls[1][1]).toMatchObject({
      target_version: 2,
      anchor_type: 'image_rect',
      file_path: 'screen.png',
      anchor: { x: 0.2, y: 0.1, w: 0.5, h: 0.4 },
      body: 'Button alignment issue',
      attachment_ref: 'https://obs.example.com/1.png',
    })
  })

  it('rejects unsafe attachment_ref schemes in composer', async () => {
    vi.spyOn(api, 'listThreads').mockResolvedValue(makeListResponse([]))
    const createSpy = vi.spyOn(api, 'createThread')

    const wrapper = mount(ThreadSidebar, {
      props: { open: true, slug: 'demo-entry', headVersion: 2, resolvedVersion: 2 },
    })
    await flushPromises()

    await wrapper.get('[data-testid="new-thread-btn"]').trigger('click')
    await wrapper.get('[data-testid="thread-body-input"]').setValue('Note')
    await wrapper.get('[data-testid="thread-attachment-ref-input"]').setValue('javascript:alert(1)')
    expect(wrapper.find('[data-testid="non-redaction-notice"]').exists()).toBe(true)
    await wrapper.get('[data-testid="thread-composer"]').trigger('submit')
    await flushPromises()

    expect(createSpy).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="composer-error"]').text()).toContain('https://')
  })

  it('handles reply, resolve, and reopen event calls', async () => {
    const openThread = makeThread({ id: 20, status: 'open' })
    const resolvedThread = makeThread({ id: 21, status: 'resolved' })
    vi.spyOn(api, 'listThreads').mockResolvedValue(makeListResponse([openThread, resolvedThread]))
    const evSpy = vi
      .spyOn(api, 'createThreadEvent')
      .mockResolvedValue(makeMutationResponse(openThread, makeEvent({ event_type: 'reply' })))

    const wrapper = mount(ThreadSidebar, {
      props: { open: true, slug: 'demo-entry', headVersion: 3, resolvedVersion: 3 },
    })
    await flushPromises()

    await wrapper.get('[data-testid="reply-input-20"]').setValue('LGTM now')
    await wrapper.get('[data-testid="reply-submit-20"]').trigger('click')
    await flushPromises()
    expect(evSpy).toHaveBeenCalledWith(
      'demo-entry',
      20,
      { event_type: 'reply', body: 'LGTM now' },
      expect.objectContaining({ idempotencyKey: expect.any(String) }),
    )

    await wrapper.get('[data-testid="resolve-btn-20"]').trigger('click')
    await flushPromises()
    expect(evSpy).toHaveBeenCalledWith(
      'demo-entry',
      20,
      { event_type: 'resolve', body: '' },
      expect.objectContaining({ idempotencyKey: expect.any(String) }),
    )

    await wrapper.get('[data-testid="reopen-btn-21"]').trigger('click')
    await flushPromises()
    expect(evSpy).toHaveBeenCalledWith(
      'demo-entry',
      21,
      { event_type: 'reopen', body: '' },
      expect.objectContaining({ idempotencyKey: expect.any(String) }),
    )
  })

  it('handles 409 CURSOR_EXPIRED by showing banner and auto-resyncing snapshot', async () => {
    const listSpy = vi
      .spyOn(api, 'listThreads')
      .mockResolvedValueOnce(makeListResponse([makeThread({ id: 30 })], 'g1:e5'))
      .mockRejectedValueOnce({
        response: { status: 409, data: { error: 'CURSOR_EXPIRED', message: 'Expired' } },
      })
      .mockResolvedValueOnce(makeListResponse([makeThread({ id: 31 })], 'g2:e1'))

    const wrapper = mount(ThreadSidebar, {
      props: { open: true, slug: 'demo-entry', headVersion: 3, resolvedVersion: 3 },
    })
    await flushPromises()

    // Trigger incremental refresh with cursor g1:e5 -> receives 409 CURSOR_EXPIRED -> auto-resyncs
    await wrapper.get('[data-testid="refresh-threads-btn"]').trigger('click')
    await flushPromises()

    expect(listSpy).toHaveBeenCalledTimes(3)
    expect(listSpy.mock.calls[1][1]).toMatchObject({ cursor: 'g1:e5' })
    expect(listSpy.mock.calls[2][1]).toMatchObject({ cursor: null })
    expect(wrapper.get('[data-testid="cursor-expired-banner"]').text()).toContain('重新同步')
    expect(wrapper.find('[data-testid="thread-card-31"]').exists()).toBe(true)
  })

  it('decouples private screenshot attachment from entry image_rect anchor and validates image file target', async () => {
    vi.spyOn(api, 'listThreads').mockResolvedValue(makeListResponse([]))
    const createSpy = vi
      .spyOn(api, 'createThread')
      .mockResolvedValue(makeMutationResponse(makeThread(), makeEvent()))

    const wrapper = mount(ThreadSidebar, {
      props: {
        open: true,
        slug: 'demo-entry',
        headVersion: 2,
        resolvedVersion: 2,
        filePaths: ['README.md', 'screen.png'],
        activeFilePath: 'README.md',
        fileImageUrls: { 'screen.png': '/api/v1/entries/demo-entry/files/99/content?v=2' },
      },
    })
    await flushPromises()

    await wrapper.get('[data-testid="new-thread-btn"]').trigger('click')
    await wrapper.get('[data-testid="anchor-type-select"]').setValue('image_rect')
    await wrapper.get('[data-testid="anchor-file-path"]').setValue('README.md')
    await wrapper.get('[data-testid="thread-body-input"]').setValue('Invalid rect on markdown')
    await wrapper.get('[data-testid="thread-composer"]').trigger('submit')
    await flushPromises()

    expect(createSpy).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="composer-error"]').text()).toContain('PNG')

    // Selecting actual PNG file resolves its image URL and succeeds
    await wrapper.get('[data-testid="anchor-file-path"]').setValue('screen.png')
    await flushPromises()
    expect(wrapper.find('img').attributes('src')).toBe('/api/v1/entries/demo-entry/files/99/content?v=2')

    await wrapper.get('[data-testid="thread-body-input"]').setValue('Valid rect on screen.png')
    await wrapper.get('[data-testid="thread-composer"]').trigger('submit')
    await flushPromises()

    expect(createSpy).toHaveBeenCalledTimes(1)
    expect(createSpy.mock.calls[0][1]).toMatchObject({
      anchor_type: 'image_rect',
      file_path: 'screen.png',
    })
  })
})
