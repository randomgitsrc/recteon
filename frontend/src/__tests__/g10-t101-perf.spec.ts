// @contract: G10-C1
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { mount, flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'
import type { DiagramBlockData, Entry } from '@/types'

describe('G10-C1: Explore-to-Detail performance contract', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('entryDetail store does not call getFileContent(slug, 0) when fileId is undefined', async () => {
    const { api } = await import('@/api/client')
    const { useEntryDetailStore } = await import('@/stores/entryDetail')

    const mockEntry: Entry = {
      id: 1,
      slug: 'perf-demo',
      summary: 'Perf demo',
      tags: [],
      status: 'active',
      files: [
        {
          id: 42,
          path: 'README.md',
          filename: 'README.md',
          language: 'markdown',
          isBinary: false,
          size: 100,
          lineCount: 5,
          is_primary: true,
          isPrimary: true,
        },
      ],
      isPublic: true,
      ownerId: 1,
      username: 'alice',
      expiresAt: '2030-01-01T00:00:00Z',
      archivedAt: null,
      createdAt: '2026-01-01T00:00:00Z',
    }

    const getEntrySpy = vi.spyOn(api, 'getEntry').mockResolvedValue(mockEntry)
    const getFileContentSpy = vi.spyOn(api, 'getFileContent').mockResolvedValue('# Hello')

    const store = useEntryDetailStore()
    await store.loadEntry('perf-demo')

    expect(getEntrySpy).toHaveBeenCalledWith('perf-demo', undefined)
    expect(getFileContentSpy).not.toHaveBeenCalledWith('perf-demo', 0)
    expect(getFileContentSpy).toHaveBeenCalledTimes(1)
    expect(getFileContentSpy).toHaveBeenCalledWith('perf-demo', 42)
    expect(store.fileContent).toBe('# Hello')
  })

  it('entryDetail store does not prefetch fileId <= 0, but prefetches positive fileId', async () => {
    const { api } = await import('@/api/client')
    const { useEntryDetailStore } = await import('@/stores/entryDetail')

    const mockEntry: Entry = {
      id: 2,
      slug: 'perf-positive',
      summary: 'Positive fileId',
      tags: [],
      status: 'active',
      files: [
        {
          id: 99,
          path: 'app.ts',
          filename: 'app.ts',
          language: 'typescript',
          isBinary: false,
          size: 50,
          lineCount: 2,
          is_primary: true,
          isPrimary: true,
        },
      ],
      isPublic: true,
      ownerId: 1,
      username: 'alice',
      expiresAt: '2030-01-01T00:00:00Z',
      archivedAt: null,
      createdAt: '2026-01-01T00:00:00Z',
    }

    vi.spyOn(api, 'getEntry').mockResolvedValue(mockEntry)
    const getFileContentSpy = vi.spyOn(api, 'getFileContent').mockResolvedValue('const x = 1')

    const store = useEntryDetailStore()
    await store.loadEntry('perf-positive', 99)

    expect(getFileContentSpy).toHaveBeenCalledTimes(1)
    expect(getFileContentSpy).toHaveBeenCalledWith('perf-positive', 99)
    expect(store.fileContent).toBe('const x = 1')
  })

  it('Axios API client configures a 15000ms timeout', async () => {
    const { api } = await import('@/api/client')
    const internalClient = (api as unknown as { client: { defaults: { timeout?: number } } }).client
    expect(internalClient.defaults.timeout).toBe(15000)
  })

  it('waitForAuthInit resolves immediately when initializing is false (no TDZ error)', async () => {
    const { waitForAuthInit } = await import('@/router')
    const mockAuthStore = reactive({ initializing: false }) as unknown as Parameters<typeof waitForAuthInit>[0]

    await expect(waitForAuthInit(mockAuthStore, 500)).resolves.toBeUndefined()
  })

  it('waitForAuthInit resolves once initializing transitions from true to false', async () => {
    const { waitForAuthInit } = await import('@/router')
    const state = reactive({ initializing: true })
    const promise = waitForAuthInit(state as unknown as Parameters<typeof waitForAuthInit>[0], 2000)

    state.initializing = false
    await expect(promise).resolves.toBeUndefined()
  })

  // contract: G11-C2
  it('router does not block landing route "/" on waitForAuthInit while auth initializes', async () => {
    const routerMod = await import('@/router')
    const { useAuthStore } = await import('@/stores/auth')
    const authStore = useAuthStore()
    authStore.initializing = true
    authStore.user = null

    expect(routerMod.AUTH_GUARDED_PATHS.has('/')).toBe(false)
    const start = Date.now()
    await routerMod.default.push('/')
    await routerMod.default.isReady()
    const elapsed = Date.now() - start

    expect(routerMod.default.currentRoute.value.path).toBe('/')
    expect(elapsed).toBeLessThan(1000)
  })

  it('useMarkdown.renderPreview paints headings and plain code blocks synchronously without Shiki', async () => {
    const { useMarkdown } = await import('@/composables/useMarkdown')
    const { renderPreview } = useMarkdown()

    const preview = renderPreview('# Title\n\nParagraph text.\n\n```ts\nconst x = 1\n```')
    expect(preview.hasCodeBlocks).toBe(true)
    expect(preview.headings.length).toBe(1)
    expect(preview.headings[0].text).toBe('Title')
    const html = preview.blocks
      .filter((b): b is { type: 'html'; html: string } => b.type === 'html')
      .map((b) => b.html)
      .join('')
    expect(html).toContain('Title')
    expect(html).toContain('Paragraph text.')
    expect(html).toContain('const x = 1')
  })

  it('useMarkdown.renderPreview marks hasCodeBlocks=false for prose-only markdown', async () => {
    const { useMarkdown } = await import('@/composables/useMarkdown')
    const { renderPreview } = useMarkdown()

    const preview = renderPreview('# Pure Prose\n\nNo fenced code blocks here.')
    expect(preview.hasCodeBlocks).toBe(false)
    expect(preview.headings[0].text).toBe('Pure Prose')
  })

  it('DiagramBlock caches getDiagramConfig across multiple mounted diagram blocks', async () => {
    const { api } = await import('@/api/client')
    const spy = vi.spyOn(api, 'getDiagramConfig').mockResolvedValue({ sanitize_enabled: true })
    const { default: DiagramBlock } = await import('@/components/DiagramBlock.vue')

    const makeBlock = (index: number): DiagramBlockData => ({
      type: 'diagram',
      lang: 'mermaid',
      code: 'graph TD; A-->B;',
      codeViewHtml: '<pre><code>graph TD; A-->B;</code></pre>',
      index,
    })

    const w1 = mount(DiagramBlock, { props: { block: makeBlock(0), theme: 'light' } })
    const w2 = mount(DiagramBlock, { props: { block: makeBlock(1), theme: 'light' } })
    const w3 = mount(DiagramBlock, { props: { block: makeBlock(2), theme: 'dark' } })

    await flushPromises()
    expect(spy).toHaveBeenCalledTimes(1)

    w1.unmount()
    w2.unmount()
    w3.unmount()
  })
})
