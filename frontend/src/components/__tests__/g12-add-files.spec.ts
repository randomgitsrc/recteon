// contract: G12-C2
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import AddFilesDialog from '@/components/AddFilesDialog.vue'
import EntryDetailView from '@/views/EntryDetailView.vue'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useEntryDetailStore } from '@/stores/entryDetail'
import type { Entry } from '@/types'

function makeEntry(overrides: Partial<Entry> = {}): Entry {
  return {
    id: 1,
    slug: 'demo-entry',
    summary: 'Demo Entry',
    tags: [],
    status: 'active',
    isPublic: true,
    ownerId: 42,
    username: 'alice',
    expiresAt: null,
    archivedAt: null,
    createdAt: '2026-12-29T00:00:00Z',
    files: [
      {
        id: 10,
        path: 'index.md',
        filename: 'index.md',
        language: 'markdown',
        isBinary: false,
        size: 12,
        lineCount: 1,
        is_primary: true,
        isPrimary: true,
      },
    ],
    ...overrides,
  }
}

describe('AddFilesDialog (G12-C2)', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
    document.body.innerHTML = ''
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('reuses FileDropZone, sends sanitized prefix + progress, and emits uploaded', async () => {
    const updatedEntry = makeEntry({
      files: [
        ...makeEntry().files,
        {
          id: 11,
          path: 'assets/images/banner.png',
          filename: 'banner.png',
          language: null,
          isBinary: true,
          size: 128,
          lineCount: 0,
          is_primary: false,
          isPrimary: false,
        },
      ],
    })

    const appendSpy = vi.spyOn(api, 'appendEntryFiles').mockImplementation(async (_slug, _files, options) => {
      options?.onUploadProgress?.(65)
      return updatedEntry
    })

    const wrapper = mount(AddFilesDialog, {
      props: {
        visible: true,
        entrySlug: 'demo-entry',
        existingPaths: ['index.md'],
      },
      attachTo: document.body,
    })

    await flushPromises()
    expect(document.body.querySelector('[data-testid="add-files-dialog"]')).not.toBeNull()
    expect(document.body.querySelector('[data-testid="publish-dropzone"]')).not.toBeNull()

    const prefixInput = document.body.querySelector('[data-testid="add-files-prefix-input"]') as HTMLInputElement
    prefixInput.value = ' /assets/images/ '
    prefixInput.dispatchEvent(new Event('input'))

    const fileInput = document.body.querySelector('[data-testid="publish-file-input"]') as HTMLInputElement
    const pngFile = new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], 'banner.png', { type: 'image/png' })
    Object.defineProperty(fileInput, 'files', { value: [pngFile], configurable: true })
    fileInput.dispatchEvent(new Event('change'))
    await flushPromises()

    expect(document.body.querySelector('[data-testid="add-files-list"]')?.textContent).toContain('banner.png')

    const submitBtn = document.body.querySelector('[data-testid="add-files-submit-btn"]') as HTMLButtonElement
    submitBtn.click()
    await flushPromises()

    expect(appendSpy).toHaveBeenCalledTimes(1)
    expect(appendSpy.mock.calls[0][0]).toBe('demo-entry')
    expect(appendSpy.mock.calls[0][1]).toHaveLength(1)
    expect(appendSpy.mock.calls[0][2]?.pathPrefix).toBe('assets/images')
    expect(appendSpy.mock.calls[0][2]?.idempotencyKey).toBeTruthy()

    const emitted = wrapper.emitted('uploaded')
    expect(emitted).toHaveLength(1)
    expect(emitted?.[0]?.[0]).toEqual({
      entry: updatedEntry,
      addedPaths: ['assets/images/banner.png'],
    })

    wrapper.unmount()
  })

  it('shows error banner and retries with the same Idempotency-Key on failure', async () => {
    const updatedEntry = makeEntry({
      files: [
        ...makeEntry().files,
        {
          id: 12,
          path: 'shot.png',
          filename: 'shot.png',
          language: null,
          isBinary: true,
          size: 64,
          lineCount: 0,
          is_primary: false,
          isPrimary: false,
        },
      ],
    })

    let calls = 0
    const appendSpy = vi.spyOn(api, 'appendEntryFiles').mockImplementation(async () => {
      calls += 1
      if (calls === 1) {
        throw { response: { status: 500, data: { error: { message: 'Temporary disk error' } } } }
      }
      return updatedEntry
    })

    const wrapper = mount(AddFilesDialog, {
      props: {
        visible: true,
        entrySlug: 'demo-entry',
        existingPaths: ['index.md'],
      },
      attachTo: document.body,
    })
    await flushPromises()

    const fileInput = document.body.querySelector('[data-testid="publish-file-input"]') as HTMLInputElement
    const pngFile = new File([new Uint8Array([1, 2, 3])], 'shot.png', { type: 'image/png' })
    Object.defineProperty(fileInput, 'files', { value: [pngFile], configurable: true })
    fileInput.dispatchEvent(new Event('change'))
    await flushPromises()

    ;(document.body.querySelector('[data-testid="add-files-submit-btn"]') as HTMLButtonElement).click()
    await flushPromises()

    const errBanner = document.body.querySelector('[data-testid="add-files-error"]')
    expect(errBanner?.textContent).toContain('Temporary disk error')

    const retryBtn = document.body.querySelector('[data-testid="add-files-retry-btn"]') as HTMLButtonElement
    expect(retryBtn).not.toBeNull()
    retryBtn.click()
    await flushPromises()

    expect(appendSpy).toHaveBeenCalledTimes(2)
    expect(appendSpy.mock.calls[0][2]?.idempotencyKey).toBe(appendSpy.mock.calls[1][2]?.idempotencyKey)
    expect(wrapper.emitted('uploaded')).toHaveLength(1)

    wrapper.unmount()
  })

  it('detects root-level duplicate files when existing entry has path: null', async () => {
    const wrapper = mount(AddFilesDialog, {
      props: {
        visible: true,
        entrySlug: 'demo-entry',
        existingPaths: ['index.md'],
      },
      attachTo: document.body,
    })
    await flushPromises()

    const fileInput = document.body.querySelector('[data-testid="publish-file-input"]') as HTMLInputElement
    const dupFile = new File(['duplicate'], 'index.md', { type: 'text/markdown' })
    Object.defineProperty(fileInput, 'files', { value: [dupFile], configurable: true })
    fileInput.dispatchEvent(new Event('change'))
    await flushPromises()

    const submitBtn = document.body.querySelector('[data-testid="add-files-submit-btn"]') as HTMLButtonElement
    expect(submitBtn.disabled).toBe(true)
    expect(document.body.textContent).toContain('index.md')
    wrapper.unmount()
  })

  it('computes addedPaths using filename fallback when backend returns path: null', async () => {
    const updatedEntry = makeEntry({
      files: [
        {
          id: 10,
          path: null,
          filename: 'index.md',
          language: 'markdown',
          isBinary: false,
          size: 12,
          lineCount: 1,
          is_primary: true,
          isPrimary: true,
        },
        {
          id: 13,
          path: null,
          filename: 'cover.png',
          language: null,
          isBinary: true,
          size: 64,
          lineCount: 0,
          is_primary: false,
          isPrimary: false,
        },
      ],
    })
    vi.spyOn(api, 'appendEntryFiles').mockResolvedValue(updatedEntry)

    const wrapper = mount(AddFilesDialog, {
      props: {
        visible: true,
        entrySlug: 'demo-entry',
        existingPaths: ['index.md'],
      },
      attachTo: document.body,
    })
    await flushPromises()

    const fileInput = document.body.querySelector('[data-testid="publish-file-input"]') as HTMLInputElement
    const pngFile = new File([new Uint8Array([1, 2, 3])], 'cover.png', { type: 'image/png' })
    Object.defineProperty(fileInput, 'files', { value: [pngFile], configurable: true })
    fileInput.dispatchEvent(new Event('change'))
    await flushPromises()

    ;(document.body.querySelector('[data-testid="add-files-submit-btn"]') as HTMLButtonElement).click()
    await flushPromises()

    const emitted = wrapper.emitted('uploaded')
    expect(emitted).toHaveLength(1)
    expect(emitted?.[0]?.[0]).toEqual({
      entry: updatedEntry,
      addedPaths: ['cover.png'],
    })
    wrapper.unmount()
  })
})

describe('EntryDetailView Add Files & ?action=upload (G12-C2)', () => {
  async function mountDetail(entry: Entry, opts: { isOwner: boolean; query?: Record<string, string> }) {
    const pinia = createPinia()
    setActivePinia(pinia)

    const authStore = useAuthStore()
    authStore.$patch({
      user: opts.isOwner
        ? { id: 42, username: 'alice', displayName: 'Alice', isActive: true, isAdmin: false, createdAt: '2026-01-01T00:00:00Z' }
        : { id: 99, username: 'bob', displayName: 'Bob', isActive: true, isAdmin: false, createdAt: '2026-01-01T00:00:00Z' },
      initializing: false,
    })

    vi.spyOn(api, 'getEntry').mockResolvedValue(entry)
    vi.spyOn(api, 'getFileContent').mockResolvedValue('# hello')
    vi.spyOn(api, 'listTeams').mockResolvedValue({ owned: [], joined: [] })
    vi.spyOn(api, 'listShares').mockResolvedValue({ shares: [], total: 0 })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:slug', name: 'entry-detail', component: EntryDetailView, props: true }],
    })
    await router.push({ path: `/${entry.slug}`, query: opts.query ?? {} })
    await router.isReady()

    const wrapper = mount(EntryDetailView, {
      props: { slug: entry.slug },
      global: {
        plugins: [pinia, router],
        stubs: {
          EntryDetailContent: true,
          EntryOriginAuditPanel: true,
          LoginDialog: true,
          ExpiresInDialog: true,
          ConfirmDialog: true,
          ShareDialog: true,
          UserMenu: true,
          StarToggle: true,
          VisibilityMenu: true,
          ThemeToggle: true,
        },
      },
      attachTo: document.body,
    })

    await flushPromises()
    return { wrapper, router }
  }

  beforeEach(() => {
    vi.restoreAllMocks()
    document.body.innerHTML = ''
    Object.defineProperty(window, 'innerWidth', { value: 1280, configurable: true })
  })

  it('shows Add Files button only for active non-expired owner entries', async () => {
    const activeOwner = await mountDetail(makeEntry(), { isOwner: true })
    expect(activeOwner.wrapper.find('[data-testid="detail-add-files-btn"]').exists()).toBe(true)
    activeOwner.wrapper.unmount()

    const nonOwner = await mountDetail(makeEntry(), { isOwner: false })
    expect(nonOwner.wrapper.find('[data-testid="detail-add-files-btn"]').exists()).toBe(false)
    nonOwner.wrapper.unmount()

    const archived = await mountDetail(makeEntry({ status: 'archived' }), { isOwner: true })
    expect(archived.wrapper.find('[data-testid="detail-add-files-btn"]').exists()).toBe(false)
    archived.wrapper.unmount()

    const expired = await mountDetail(makeEntry({ expiresAt: '2020-01-01T00:00:00Z' }), { isOwner: true })
    expect(expired.wrapper.find('[data-testid="detail-add-files-btn"]').exists()).toBe(false)
    expired.wrapper.unmount()
  })

  it('opens AddFilesDialog and cleans action query for owner deep-link', async () => {
    const { wrapper, router } = await mountDetail(makeEntry(), {
      isOwner: true,
      query: { action: 'upload', tab: 'info' },
    })

    expect(document.body.querySelector('[data-testid="add-files-dialog"]')).not.toBeNull()
    expect(router.currentRoute.value.query.action).toBeUndefined()
    expect(router.currentRoute.value.query.tab).toBe('info')
    wrapper.unmount()
  })

  it('silently ignores ?action=upload for non-owner', async () => {
    const { wrapper } = await mountDetail(makeEntry(), {
      isOwner: false,
      query: { action: 'upload' },
    })

    expect(document.body.querySelector('[data-testid="add-files-dialog"]')).toBeNull()
    wrapper.unmount()
  })

  it('updates entryDetail store in-place after applyUpdatedEntry without reload', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useEntryDetailStore()
    store.currentEntry = makeEntry()
    store.activeFile = makeEntry().files[0]

    const updated = makeEntry({
      files: [
        ...makeEntry().files,
        {
          id: 99,
          path: 'assets/logo.png',
          filename: 'logo.png',
          language: null,
          isBinary: true,
          size: 256,
          lineCount: 0,
          is_primary: false,
          isPrimary: false,
        },
      ],
    })

    await store.applyUpdatedEntry(updated, 'assets/logo.png')
    expect(store.currentEntry?.files).toHaveLength(2)
    expect(store.isMultiFile).toBe(true)
    expect(store.activeFile?.path).toBe('assets/logo.png')
    expect(store.fileContent).toBe('')
  })

  it('passes filename fallback in existingPaths when entry files have path: null', async () => {
    const entryWithNullPath = makeEntry({
      files: [
        {
          id: 10,
          path: null,
          filename: 'root-readme.md',
          language: 'markdown',
          isBinary: false,
          size: 12,
          lineCount: 1,
          is_primary: true,
          isPrimary: true,
        },
      ],
    })
    const { wrapper } = await mountDetail(entryWithNullPath, {
      isOwner: true,
      query: { action: 'upload' },
    })

    const dialog = wrapper.findComponent(AddFilesDialog)
    expect(dialog.props('existingPaths')).toEqual(['root-readme.md'])
    wrapper.unmount()
  })

  it('uses extended 120s timeout for appendEntryFiles multipart upload', async () => {
    const axiosClient = (api as unknown as { client: { post: (...args: unknown[]) => Promise<unknown> } }).client
    const postSpy = vi.spyOn(axiosClient, 'post').mockResolvedValue({
      data: {
        id: 1,
        slug: 'demo-entry',
        summary: 'Demo',
        tags: [],
        status: 'active',
        is_public: true,
        owner_id: 42,
        username: 'alice',
        expires_at: null,
        archived_at: null,
        created_at: '2026-12-29T00:00:00Z',
        files: [],
      },
    })

    await api.appendEntryFiles('demo-entry', [new File(['abc'], 'a.txt', { type: 'text/plain' })])
    expect(postSpy).toHaveBeenCalledTimes(1)
    const config = postSpy.mock.calls[0][2] as { timeout?: number }
    expect(config.timeout).toBe(120_000)
  })
})
