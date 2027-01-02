// @contract: G16-C5
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { ref, nextTick } from 'vue'
import router from '@/router'
import { createPinia, setActivePinia } from 'pinia'
import { api } from '@/api/client'
import { useEntryDetailStore } from '@/stores/entryDetail'
import { useRouteDrivenLoad } from '@/composables/useEntryDetailUrlSync'
import EntryDetailBanners from '@/components/EntryDetailBanners.vue'
import VersionBar from '@/components/VersionBar.vue'
import PublishRevisionDialog from '@/components/PublishRevisionDialog.vue'
import RevisionHistoryDrawer from '@/components/RevisionHistoryDrawer.vue'
import type { Entry, RevisionListResponse, CreateRevisionResponse } from '@/types'

describe('G16 Revisions Web UI (T105)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  describe('Routing & non-redirecting pinned links', () => {
    it('registers /r/:entryUid/:version pointing to EntryDetailView without redirecting', () => {
      const resolved = router.resolve('/r/ent_abc123/2')
      expect(resolved.name).toBe('pinned-revision')
      expect(resolved.path).toBe('/r/ent_abc123/2')
      expect(resolved.redirectedFrom).toBeUndefined()
      expect(resolved.params.entryUid).toBe('ent_abc123')
      expect(resolved.params.version).toBe('2')
    })

    it('loads pinned revision via loadPinnedRevision when route has entryUid & version', async () => {
      const loadEntry = vi.fn().mockResolvedValue(undefined)
      const loadPinnedRevision = vi.fn().mockResolvedValue(undefined)
      const currentEntry = ref<Entry | null>(null)
      const suppressUrlSync = ref(false)
      const syncUrl = vi.fn()
      const shareErrorState = ref(false)

      const { loadFromRoute } = useRouteDrivenLoad(
        { query: {}, params: { entryUid: 'ent_xyz', version: '3' } },
        { loadEntry, loadPinnedRevision, error: null },
        currentEntry,
        suppressUrlSync,
        syncUrl,
        shareErrorState,
        nextTick,
      )

      await loadFromRoute('')
      expect(loadPinnedRevision).toHaveBeenCalledWith('ent_xyz', 3, undefined, undefined)
      expect(loadEntry).not.toHaveBeenCalled()
    })

    it('loads versioned entry via ?v=:version query param', async () => {
      const loadEntry = vi.fn().mockResolvedValue(undefined)
      const currentEntry = ref<Entry | null>(null)
      const suppressUrlSync = ref(false)
      const syncUrl = vi.fn()
      const shareErrorState = ref(false)

      const { loadFromRoute } = useRouteDrivenLoad(
        { query: { v: '2' }, params: {} },
        { loadEntry, error: null },
        currentEntry,
        suppressUrlSync,
        syncUrl,
        shareErrorState,
        nextTick,
      )

      await loadFromRoute('my-slug')
      expect(loadEntry).toHaveBeenCalledWith('my-slug', undefined, undefined, 2)
    })
  })

  describe('EntryDetailBanners historical banner', () => {
    it('renders historical banner and emits view-latest-version without auto-redirecting', async () => {
      const wrapper = mount(EntryDetailBanners, {
        props: {
          isExpiredButActive: false,
          isArchived: false,
          isOwner: false,
          isHistorical: true,
          resolvedVersion: 2,
          headVersion: 5,
        },
      })

      const banner = wrapper.get('[data-testid="historical-version-banner"]')
      expect(banner.text()).toContain('v2')
      const btn = wrapper.get('[data-testid="view-latest-version-btn"]')
      expect(btn.text()).toContain('v5')
      await btn.trigger('click')
      expect(wrapper.emitted('view-latest-version')).toHaveLength(1)
    })
  })

  describe('VersionBar switcher & pinned link copy', () => {
    it('loads revisions from listRevisions and emits select-version', async () => {
      const mockList: RevisionListResponse = {
        entry_uid: 'ent_001',
        slug: 'demo',
        head_version: 2,
        audience_generation: 1,
        team_history_start_version: 1,
        visible_from_version: 1,
        access_role: 'owner',
        total: 2,
        limit: 50,
        offset: 0,
        items: [
          {
            entry_uid: 'ent_001',
            slug: 'demo',
            version: 2,
            parent_version: 1,
            message: 'Second revision',
            change_summary: 'Second revision',
            author: 'alice',
            author_id: 1,
            created_at: '2027-01-01T00:00:00Z',
            file_count: 1,
            total_size: 120,
            primary_file: 'README.md',
            primary_path: 'README.md',
            manifest_sha256: 'abc',
            restored_from_version: null,
            pinned_url: '/r/ent_001/2',
          },
          {
            entry_uid: 'ent_001',
            slug: 'demo',
            version: 1,
            parent_version: null,
            message: 'Initial',
            change_summary: 'Initial',
            author: 'alice',
            author_id: 1,
            created_at: '2027-01-01T00:00:00Z',
            file_count: 1,
            total_size: 100,
            primary_file: 'README.md',
            primary_path: 'README.md',
            manifest_sha256: 'def',
            restored_from_version: null,
            pinned_url: '/r/ent_001/1',
          },
        ],
      }
      const spy = vi.spyOn(api, 'listRevisions').mockResolvedValue(mockList)

      const wrapper = mount(VersionBar, {
        props: {
          slug: 'demo',
          entryUid: 'ent_001',
          headVersion: 2,
          resolvedVersion: 2,
          isHistorical: false,
          canPublish: true,
        },
      })

      expect(wrapper.get('[data-testid="version-badge"]').text()).toBe('v2')
      await wrapper.get('[data-testid="version-switcher-btn"]').trigger('click')
      await flushPromises()

      expect(spy).toHaveBeenCalledWith('demo', { limit: 50, offset: 0 })
      await wrapper.get('[data-testid="version-option-1"]').trigger('click')
      expect(wrapper.emitted('select-version')?.[0]).toEqual([1])
    })

    it('copies pinned link using ${origin}/r/${entry_uid}/${resolved_version}', async () => {
      const writeText = vi.fn().mockResolvedValue(undefined)
      Object.defineProperty(navigator, 'clipboard', {
        value: { writeText },
        configurable: true,
      })

      const wrapper = mount(VersionBar, {
        props: {
          slug: 'demo',
          entryUid: 'ent_pin42',
          headVersion: 5,
          resolvedVersion: 3,
          isHistorical: true,
        },
      })

      await wrapper.get('[data-testid="copy-pinned-link-btn"]').trigger('click')
      await flushPromises()

      const expected = `${window.location.origin}/r/ent_pin42/3`
      expect(writeText).toHaveBeenCalledWith(expected)
      expect(wrapper.emitted('copied-pinned-link')?.[0]).toEqual([expected])
    })
  })

  describe('PublishRevisionDialog payload, exposure guard & conflict draft preservation', () => {
    it('enforces exposure confirmation checkbox on public entries', async () => {
      const wrapper = mount(PublishRevisionDialog, {
        props: {
          visible: true,
          entrySlug: 'pub-entry',
          entryUid: 'ent_pub',
          headVersion: 1,
          existingPaths: ['old.md', 'keep.md'],
          isPublic: true,
        },
        global: { stubs: { teleport: true } },
      })

      await wrapper.get('[data-testid="publish-revision-toggle-remove-old.md"]').trigger('click')
      await flushPromises()
      expect(wrapper.get('[data-testid="publish-revision-submit-btn"]').attributes('disabled')).toBeDefined()

      const exposureCheckbox = wrapper.get('[data-testid="publish-revision-exposure-checkbox"]')
      await exposureCheckbox.setValue(true)
      await flushPromises()
      expect((exposureCheckbox.element as HTMLInputElement).checked).toBe(true)
      expect(wrapper.get('[data-testid="publish-revision-submit-btn"]').attributes('disabled')).toBeUndefined()
    })

    it('assembles rename/remove/primary_file/message payload and preserves draft on 409 conflict', async () => {
      const mockResult: CreateRevisionResponse = {
        entry_uid: 'ent_1',
        slug: 'doc',
        version: 4,
        parent_version: 3,
        head_version: 4,
        manifest_sha256: 'hash',
        primary_path: 'docs/guide.md',
        status: 'committed',
        is_replayed: false,
        restored_from_version: null,
        pinned_url: '/r/ent_1/4',
        files: [],
      }

      const createSpy = vi
        .spyOn(api, 'createRevision')
        .mockRejectedValueOnce({
          response: {
            status: 409,
            data: {
              error: 'version_conflict',
              message: 'Version conflict',
              current_version: 3,
            },
          },
        })
        .mockResolvedValueOnce(mockResult)

      const getEntrySpy = vi.spyOn(api, 'getEntry').mockResolvedValue({
        id: 1,
        slug: 'doc',
        summary: 'Doc',
        tags: [],
        status: 'active',
        files: [],
        isPublic: false,
        ownerId: 1,
        username: 'alice',
        expiresAt: null,
        archivedAt: null,
        createdAt: '2027-01-01T00:00:00Z',
        head_version: 3,
        audience_generation: 2,
      })

      const wrapper = mount(PublishRevisionDialog, {
        props: {
          visible: true,
          entrySlug: 'doc',
          entryUid: 'ent_1',
          headVersion: 2,
          audienceGeneration: 1,
          existingPaths: ['guide.md', 'obsolete.txt'],
          isPublic: false,
        },
        global: { stubs: { teleport: true } },
      })

      await wrapper.get('[data-testid="publish-revision-message-input"]').setValue('Rename guide & drop obsolete')
      await wrapper.get('[data-testid="publish-revision-rename-guide.md"]').setValue('docs/guide.md')
      await wrapper.get('[data-testid="publish-revision-toggle-remove-obsolete.txt"]').trigger('click')
      await wrapper.get('[data-testid="publish-revision-primary-select"]').setValue('docs/guide.md')

      // First submit hits 409 conflict
      await wrapper.get('[data-testid="publish-revision-submit-btn"]').trigger('click')
      await flushPromises()

      expect(createSpy).toHaveBeenNthCalledWith(
        1,
        'doc',
        expect.objectContaining({
          base_version: 2,
          expected_version: 2,
          entry_uid: 'ent_1',
          audience_generation: 1,
          message: 'Rename guide & drop obsolete',
          primary_file: 'docs/guide.md',
          renames: [{ from: 'guide.md', to: 'docs/guide.md' }],
          remove_paths: ['obsolete.txt'],
        }),
        { ifMatch: '"v2"' },
      )

      const conflictBanner = wrapper.get('[data-testid="publish-revision-conflict-banner"]')
      expect(conflictBanner.text()).toContain('v3')
      // Draft preserved
      expect((wrapper.get('[data-testid="publish-revision-message-input"]').element as HTMLInputElement).value)
        .toBe('Rename guide & drop obsolete')

      // Refresh baseline and retry
      await wrapper.get('[data-testid="publish-revision-refresh-baseline-btn"]').trigger('click')
      await flushPromises()
      expect(getEntrySpy).toHaveBeenCalledWith('doc')

      await wrapper.get('[data-testid="publish-revision-submit-btn"]').trigger('click')
      await flushPromises()

      expect(createSpy).toHaveBeenNthCalledWith(
        2,
        'doc',
        expect.objectContaining({
          base_version: 3,
          expected_version: 3,
          audience_generation: 2,
          message: 'Rename guide & drop obsolete',
          renames: [{ from: 'guide.md', to: 'docs/guide.md' }],
          remove_paths: ['obsolete.txt'],
        }),
        { ifMatch: '"v3"' },
      )
      expect(wrapper.emitted('published')?.[0]).toEqual([mockResult])
    })
  })

  describe('RevisionHistoryDrawer restore-from-version contract', () => {
    it('sends restore_from_version with baseline and If-Match header', async () => {
      vi.spyOn(api, 'listRevisions').mockResolvedValue({
        entry_uid: 'ent_r',
        slug: 'restore-demo',
        head_version: 3,
        audience_generation: 1,
        team_history_start_version: 1,
        visible_from_version: 1,
        access_role: 'owner',
        total: 2,
        limit: 100,
        offset: 0,
        items: [
          {
            entry_uid: 'ent_r',
            slug: 'restore-demo',
            version: 3,
            parent_version: 2,
            message: 'Current',
            change_summary: 'Current',
            author: 'alice',
            author_id: 1,
            created_at: '2027-01-01T00:00:00Z',
            file_count: 1,
            total_size: 10,
            primary_file: 'a.md',
            primary_path: 'a.md',
            manifest_sha256: 'm3',
            restored_from_version: null,
            pinned_url: '/r/ent_r/3',
          },
          {
            entry_uid: 'ent_r',
            slug: 'restore-demo',
            version: 1,
            parent_version: null,
            message: 'First',
            change_summary: 'First',
            author: 'alice',
            author_id: 1,
            created_at: '2027-01-01T00:00:00Z',
            file_count: 1,
            total_size: 10,
            primary_file: 'a.md',
            primary_path: 'a.md',
            manifest_sha256: 'm1',
            restored_from_version: null,
            pinned_url: '/r/ent_r/1',
          },
        ],
      })

      const restoredResp: CreateRevisionResponse = {
        entry_uid: 'ent_r',
        slug: 'restore-demo',
        version: 4,
        parent_version: 3,
        head_version: 4,
        manifest_sha256: 'm1',
        primary_path: 'a.md',
        status: 'committed',
        is_replayed: false,
        restored_from_version: 1,
        pinned_url: '/r/ent_r/4',
        files: [],
      }
      const createSpy = vi.spyOn(api, 'createRevision').mockResolvedValue(restoredResp)

      const wrapper = mount(RevisionHistoryDrawer, {
        props: {
          open: false,
          slug: 'restore-demo',
          entryUid: 'ent_r',
          headVersion: 3,
          currentVersion: 3,
          audienceGeneration: 1,
          canRestore: true,
        },
        global: { stubs: { teleport: true } },
      })

      await wrapper.setProps({ open: true })
      await flushPromises()

      expect(wrapper.find('[data-testid="revision-restore-btn-3"]').exists()).toBe(false)
      await wrapper.get('[data-testid="revision-restore-btn-1"]').trigger('click')
      await flushPromises()
      // T105 P2: restore requires explicit exposure confirmation before calling createRevision
      expect(createSpy).not.toHaveBeenCalled()
      expect(wrapper.find('[data-testid="revision-restore-confirm-1"]').exists()).toBe(true)
      await wrapper.get('[data-testid="revision-restore-confirm-btn-1"]').trigger('click')
      await flushPromises()

      expect(createSpy).toHaveBeenCalledWith(
        'restore-demo',
        expect.objectContaining({
          base_version: 3,
          expected_version: 3,
          entry_uid: 'ent_r',
          audience_generation: 1,
          restore_from_version: 1,
        }),
        { ifMatch: '"v3"' },
      )
      expect(wrapper.emitted('restored')?.[0]).toEqual([restoredResp])
    })

    it('loads revisions immediately when mounted lazily with open=true (E2E regression)', async () => {
      const listSpy = vi.spyOn(api, 'listRevisions').mockResolvedValue({
        entry_uid: 'ent_lazy',
        slug: 'lazy-demo',
        head_version: 2,
        audience_generation: 1,
        team_history_start_version: 1,
        visible_from_version: 1,
        access_role: 'owner',
        total: 2,
        limit: 100,
        offset: 0,
        items: [
          {
            entry_uid: 'ent_lazy',
            slug: 'lazy-demo',
            version: 2,
            parent_version: 1,
            message: 'Lazy v2',
            change_summary: 'Lazy v2',
            author: 'alice',
            author_id: 1,
            created_at: '2027-01-02T00:00:00Z',
            file_count: 1,
            total_size: 12,
            primary_file: 'a.md',
            primary_path: 'a.md',
            manifest_sha256: 'm2',
            restored_from_version: null,
            pinned_url: '/r/ent_lazy/2',
          },
        ],
      })

      const wrapper = mount(RevisionHistoryDrawer, {
        props: {
          open: true,
          slug: 'lazy-demo',
          entryUid: 'ent_lazy',
          headVersion: 2,
          currentVersion: 2,
          audienceGeneration: 1,
          canRestore: true,
        },
        global: { stubs: { teleport: true } },
      })
      await flushPromises()

      expect(listSpy).toHaveBeenCalledWith('lazy-demo', { limit: 100, offset: 0 })
      expect(wrapper.text()).toContain('Lazy v2')
    })
  })

  describe('entryDetail store historical/pinned content forwarding (E2E regression)', () => {
    it('forwards resolved_version and shareToken to api.getFileContent on historical share load', async () => {
      setActivePinia(createPinia())
      const store = useEntryDetailStore()
      vi.spyOn(api, 'getEntry').mockResolvedValue({
        id: 1,
        slug: 'pinned-demo',
        summary: 'Pinned',
        isPublic: true,
        author: 'alice',
        createdAt: '2027-01-01T00:00:00Z',
        updatedAt: '2027-01-02T00:00:00Z',
        head_version: 2,
        resolved_version: 1,
        is_historical: true,
        files: [{ id: 10, filename: 'design.md', path: 'design.md', size: 20, language: 'markdown', isBinary: false }],
      } as any)
      const contentSpy = vi.spyOn(api, 'getFileContent').mockResolvedValue('# V1 BODY')

      await store.loadEntry('pinned-demo', undefined, 'tok_v1_share')

      expect(contentSpy).toHaveBeenCalledWith('pinned-demo', 10, {
        version: 1,
        shareToken: 'tok_v1_share',
      })
      expect(store.fileContent).toBe('# V1 BODY')
    })
  })
})
