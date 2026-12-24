// @contract: G7-C2
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import BinaryFileCard from '../BinaryFileCard.vue'
import ImageViewer from '../ImageViewer.vue'
import HtmlViewer from '../HtmlViewer.vue'
import EntryDetailMobileBar from '../EntryDetailMobileBar.vue'
import { IsMobileKey, ZenModeKey } from '@/composables/entryDetailKeys'
import { buildPathMap, resolvePath } from '@/utils/path-map'
import type { Entry, File } from '@/types'

function makeFile(overrides: Partial<File> = {}): File {
  return {
    id: 1,
    filename: 'archive.zip',
    path: 'dist/archive.zip',
    language: 'binary',
    size: 2048,
    lineCount: 0,
    isBinary: true,
    ...overrides,
  }
}

function makeEntry(overrides: Partial<Entry> = {}): Entry {
  return {
    id: 1,
    slug: 'priv01',
    summary: 'Private Entry',
    username: 'tester',
    ownerId: 1,
    isPublic: false,
    status: 'active',
    createdAt: '2026-12-23T00:00:00Z',
    updatedAt: '2026-12-23T00:00:00Z',
    expiresAt: null,
    archivedAt: null,
    tags: [],
    files: [makeFile()],
    ...overrides,
  }
}

describe('G7-C2: BinaryFileCard', () => {
  it('renders filename, path, MIME fallback, formatted size and invokes downloadFile', async () => {
    const downloadFile = vi.fn()
    const wrapper = mount(BinaryFileCard, {
      props: {
        file: makeFile({ filename: 'bundle.zip', path: 'build/bundle.zip', size: 2048 }),
        downloadFile,
      },
    })

    expect(wrapper.find('[data-testid="binary-file-card"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('bundle.zip')
    expect(wrapper.text()).toContain('build/bundle.zip')
    expect(wrapper.text()).toContain('application/octet-stream')
    expect(wrapper.text()).toContain('2.0 KB')

    await wrapper.find('[data-testid="binary-download-btn"]').trigger('click')
    expect(downloadFile).toHaveBeenCalledTimes(1)
  })
})

describe('G7-C2: ImageViewer pre-fetch size gate', () => {
  const originalFetch = globalThis.fetch

  beforeEach(() => {
    globalThis.fetch = vi.fn()
  })

  afterEach(() => {
    globalThis.fetch = originalFetch
    vi.restoreAllMocks()
  })

  it('skips fetch and shows manual load gate when size > 10MB', async () => {
    const wrapper = mount(ImageViewer, {
      props: {
        filename: 'huge.png',
        slug: 'abc123',
        fileId: 42,
        size: 11 * 1024 * 1024,
      },
    })
    await flushPromises()
    await nextTick()

    expect(globalThis.fetch).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('11.0 MB')
    expect(wrapper.text()).toContain('点击加载')
  })
})

describe('G7-C2: HtmlViewer sandbox, server-trusted render-report, and sibling navigation', () => {
  const originalFetch = globalThis.fetch

  afterEach(() => {
    globalThis.fetch = originalFetch
    vi.restoreAllMocks()
  })

  it('uses ?inject=auto, ignores spoofed iframe inject-report postMessage, and loads server render-report', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        version: 1,
        requested: 2,
        inlined: 1,
        skipped: [{ file_id: 12, filename: 'big.png', path: 'img/big.png', reason: 'binary_too_large', size: 900000 }],
      }),
    })
    globalThis.fetch = fetchMock as unknown as typeof fetch

    const downloadPack = vi.fn()
    const wrapper = mount(HtmlViewer, {
      props: {
        slug: 'demo01',
        fileId: 10,
        file: makeFile({ id: 10, filename: 'index.html', path: 'index.html', language: 'html', isBinary: false }),
        content: '<h1>Demo</h1>',
        siblingFileIds: [11, 12],
        downloadPack,
      },
      attachTo: document.body,
    })

    await flushPromises()
    await nextTick()

    const iframe = wrapper.find('iframe')
    expect(iframe.exists()).toBe(true)
    expect(iframe.attributes('src')).toBe('/api/v1/entries/demo01/files/10/render?inject=auto')
    expect(iframe.attributes('sandbox')).toBe('allow-scripts allow-forms')
    expect(iframe.attributes('sandbox')).not.toContain('allow-same-origin')

    // Server-trusted /render-report was fetched and rendered
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/entries/demo01/files/10/render-report?inject=auto',
      expect.objectContaining({ credentials: 'same-origin' }),
    )
    const banner = wrapper.find('[data-testid="inject-report-banner"]')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('1/2')
    expect(banner.text()).toContain('big.png: 二进制资源超限')

    const iframeWindow = (iframe.element as HTMLIFrameElement).contentWindow

    // Spoofed iframe inject-report postMessage MUST NOT overwrite server-trusted diagnostics
    window.dispatchEvent(new MessageEvent('message', {
      origin: 'null',
      data: {
        type: 'recteon:inject-report',
        report: {
          version: 1,
          inlined: 0,
          requested: 99,
          skipped: [{ file_id: 999, filename: 'spoofed.js', path: 'spoofed.js', reason: 'not_found', size: 1 }],
        },
      },
      source: iframeWindow,
    }))
    await nextTick()
    expect(wrapper.find('[data-testid="inject-report-banner"]').text()).toContain('big.png')
    expect(wrapper.find('[data-testid="inject-report-banner"]').text()).not.toContain('spoofed.js')

    // Foreign source navigate-file message must be ignored
    window.dispatchEvent(new MessageEvent('message', {
      origin: 'null',
      data: { type: 'recteon:navigate-file', fileId: 11 },
      source: window,
    }))
    await nextTick()
    expect(wrapper.emitted('navigate-file')).toBeUndefined()

    // Valid source navigate-file for known sibling -> emitted
    window.dispatchEvent(new MessageEvent('message', {
      origin: 'null',
      data: { type: 'recteon:navigate-file', fileId: 11 },
      source: iframeWindow,
    }))
    await nextTick()
    expect(wrapper.emitted('navigate-file')).toEqual([[11]])

    // Valid source navigate-file for unknown fileId -> ignored
    window.dispatchEvent(new MessageEvent('message', {
      origin: 'null',
      data: { type: 'recteon:navigate-file', fileId: 999 },
      source: iframeWindow,
    }))
    await nextTick()
    expect(wrapper.emitted('navigate-file')).toHaveLength(1)

    await wrapper.find('[data-testid="inject-report-download-btn"]').trigger('click')
    expect(downloadPack).toHaveBeenCalledTimes(1)

    wrapper.unmount()
  })
})

describe('G7-C2: path-map root-relative nested path resolution', () => {
  it('resolves /assets/logo.png even when basename logo.png is ambiguous', () => {
    const pathMap = buildPathMap([
      { id: 1, path: 'assets/logo.png', filename: 'logo.png' },
      { id: 2, path: 'other/logo.png', filename: 'logo.png' },
    ])

    expect(pathMap.has('logo.png')).toBe(false)
    expect(resolvePath('/assets/logo.png', pathMap)).toBe(1)
    expect(resolvePath('/other/logo.png', pathMap)).toBe(2)
  })
})

describe('G7-C2: EntryDetailMobileBar share button', () => {
  it('shows mobile share button for private entries and emits toggle-share-dialog', async () => {
    const wrapper = mount(EntryDetailMobileBar, {
      props: {
        isMultiFile: false,
        isMarkdown: false,
        tocHeadings: [],
        isBinary: false,
        canWrap: false,
        canCopy: true,
        wrapEnabled: false,
        showFileDrawer: false,
        showTocDrawer: false,
        overflowItems: [],
        currentEntry: makeEntry(),
        sourceViewMode: false,
        isRichRenderable: false,
        authState: 'authenticated',
        activeFile: null,
        slug: 'priv01',
        showShareButton: true,
        shareDialogOpen: false,
        activeShareCount: 2,
      },
      global: {
        provide: {
          [IsMobileKey as symbol]: ref(true),
          [ZenModeKey as symbol]: ref(false),
        },
        stubs: {
          StarToggle: true,
          OverflowMenu: true,
          ShareDialog: true,
        },
      },
    })

    const shareBtn = wrapper.find('[data-testid="mobile-bar-share-btn"]')
    expect(shareBtn.exists()).toBe(true)
    expect(shareBtn.text()).toContain('2')

    await shareBtn.trigger('click')
    expect(wrapper.emitted('toggle-share-dialog')).toEqual([[true]])
  })
})
