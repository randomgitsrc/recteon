// @vitest-environment node
import { describe, it, expect, vi, beforeEach } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import axios from 'axios'
import { computeQuotaMetric, formatQuotaBytes, buildQuotaMetrics } from '@/composables/useQuotaUsage'
import { createQuickPasteDraft, QUICK_PUBLISH_PRESETS } from '@/composables/useQuickPublish'
import { validatePublishForm, buildEntryPayload } from '@/composables/usePublishValidation'

vi.mock('axios')

const mockAxios = axios as unknown as {
  create: () => {
    get: ReturnType<typeof vi.fn>
    post: ReturnType<typeof vi.fn>
    patch: ReturnType<typeof vi.fn>
    delete: ReturnType<typeof vi.fn>
    interceptors: { response: { use: ReturnType<typeof vi.fn> } }
  }
}

const repoFrontendRoot = path.resolve(__dirname, '../..')

describe('T013: Console Quick Publish & Tenant Quota Usage Panel', () => {
  describe('BDD-1: api.getQuota() and api.getLimits() map tenant quota fields from backend', () => {
    let mockGet: ReturnType<typeof vi.fn>

    beforeEach(() => {
      vi.resetModules()
      mockGet = vi.fn()
      mockAxios.create = vi.fn(() => ({
        get: mockGet,
        post: vi.fn(),
        patch: vi.fn(),
        delete: vi.fn(),
        interceptors: { response: { use: vi.fn() } },
      }))
    })

    it('fetches GET /auth/quota and transforms snake_case to camelCase UserQuota', async () => {
      mockGet.mockResolvedValue({
        data: {
          used_entries: 12,
          max_entries: 500,
          used_files: 34,
          max_files: 2000,
          used_storage_bytes: 1_048_576,
          max_storage_bytes: 524_288_000,
        },
      })
      const { api } = await import('@/api/client')
      const quota = await api.getQuota()
      expect(mockGet).toHaveBeenCalledWith('/auth/quota')
      expect(quota).toEqual({
        usedEntries: 12,
        maxEntries: 500,
        usedFiles: 34,
        maxFiles: 2000,
        usedStorageBytes: 1_048_576,
        maxStorageBytes: 524_288_000,
      })
    })

    it('maps optional user quota caps in api.getLimits()', async () => {
      mockGet.mockResolvedValue({
        data: {
          default_expires_in: '15d',
          max_file_size: 20_971_520,
          max_entry_files: 50,
          max_entry_size: 104_857_600,
          max_slug_length: 64,
          max_summary_length: 500,
          max_user_entries: 500,
          max_user_files: 2000,
          max_user_storage_bytes: 524_288_000,
        },
      })
      const { api } = await import('@/api/client')
      const limits = await api.getLimits()
      expect(limits.maxUserEntries).toBe(500)
      expect(limits.maxUserFiles).toBe(2000)
      expect(limits.maxUserStorageBytes).toBe(524_288_000)
    })
  })

  describe('BDD-2: Quota usage metrics compute percentages, thresholds, unlimited caps, and human-readable bytes', () => {
    it('computes ok, warning (>=80%), exceeded (>=100%), and unlimited (max=0) states accurately', () => {
      const ok = computeQuotaMetric('Entries', 10, 100)
      expect(ok.status).toBe('ok')
      expect(ok.percent).toBe(10)
      expect(ok.unlimited).toBe(false)

      const warn = computeQuotaMetric('Files', 85, 100)
      expect(warn.status).toBe('warning')
      expect(warn.percent).toBe(85)

      const exceeded = computeQuotaMetric('Storage', 120, 100)
      expect(exceeded.status).toBe('exceeded')
      expect(exceeded.percent).toBe(100)

      const unlimited = computeQuotaMetric('Entries', 42, 0)
      expect(unlimited.unlimited).toBe(true)
      expect(unlimited.status).toBe('ok')
      expect(unlimited.percent).toBe(0)
    })

    it('formats byte sizes cleanly and builds all 3 quota dimensions', () => {
      expect(formatQuotaBytes(0)).toBe('0 B')
      expect(formatQuotaBytes(512)).toBe('512 B')
      expect(formatQuotaBytes(1536)).toBe('1.5 KB')
      expect(formatQuotaBytes(10 * 1024 * 1024)).toBe('10.0 MB')
      expect(formatQuotaBytes(1024 * 1024 * 1024)).toBe('1.00 GB')

      const metrics = buildQuotaMetrics({
        usedEntries: 400,
        maxEntries: 500,
        usedFiles: 100,
        maxFiles: 2000,
        usedStorageBytes: 524_288_000,
        maxStorageBytes: 524_288_000,
      })
      expect(metrics).toHaveLength(3)
      expect(metrics[0].key).toBe('entries')
      expect(metrics[0].status).toBe('warning')
      expect(metrics[1].key).toBe('files')
      expect(metrics[1].status).toBe('ok')
      expect(metrics[2].key).toBe('storage')
      expect(metrics[2].status).toBe('exceeded')
    })
  })

  describe('BDD-3: Quick Publish paste composer builds valid UTF-8 PublishFileDraft and rejects empty/invalid inputs', () => {
    it('creates UTF-8 encoded text draft that passes validatePublishForm and buildEntryPayload', () => {
      expect(QUICK_PUBLISH_PRESETS.length).toBeGreaterThanOrEqual(4)
      const content = '# 快速发布\n\nRendered for humans. Structured for agents.\n'
      const result = createQuickPasteDraft('notes/report.md', content)

      expect(result.error).toBe('')
      expect(result.draft).not.toBeNull()
      const draft = result.draft!
      expect(draft.filename).toBe('report.md')
      expect(draft.path).toBe('notes/report.md')
      expect(draft.isBinary).toBe(false)
      expect(draft.encoded).toBe(content)
      expect(draft.size).toBe(new TextEncoder().encode(content).byteLength)

      const validation = validatePublishForm(
        {
          summary: 'Quick pasted report',
          slug: '',
          tags: ['quick-publish'],
          isPublic: true,
          expiresIn: '15d',
          teamId: null,
          files: [draft],
        },
        {
          defaultExpiresIn: '15d',
          maxFileSize: 20_971_520,
          maxEntryFiles: 50,
          maxEntrySize: 104_857_600,
          maxSlugLength: 64,
          maxSummaryLength: 500,
        },
      )
      expect(validation.ok).toBe(true)

      const payload = buildEntryPayload(
        {
          summary: 'Quick pasted report',
          slug: '',
          tags: ['quick-publish'],
          isPublic: true,
          expiresIn: '15d',
          teamId: null,
          files: [draft],
        },
        null,
        'idem-quick-1',
      )
      expect(payload.files).toEqual([
        { filename: 'report.md', path: 'notes/report.md', content },
      ])
    })

    it('rejects empty content or unsafe relative paths', () => {
      const emptyContent = createQuickPasteDraft('note.md', '   ')
      expect(emptyContent.draft).toBeNull()
      expect(emptyContent.error).toBeTruthy()

      const unsafePath = createQuickPasteDraft('../secret.md', 'hello')
      expect(unsafePath.draft).toBeNull()
      expect(unsafePath.error).toContain('..')

      const absPath = createQuickPasteDraft('/etc/hosts', 'hello')
      expect(absPath.draft).toBeNull()
      expect(absPath.error).toContain('/')
    })
  })

  describe('BDD-4: PublishView and ProfileTab integrate QuotaUsagePanel and Quick Publish controls', () => {
    it('PublishView.vue mounts QuotaUsagePanel and Quick Paste mode while preserving TPV0100 testids', () => {
      const publishView = fs.readFileSync(path.join(repoFrontendRoot, 'src/views/PublishView.vue'), 'utf-8')
      expect(publishView).toContain('QuotaUsagePanel')
      expect(publishView).toContain('data-testid="publish-mode-upload"')
      expect(publishView).toContain('data-testid="publish-mode-quick"')
      expect(publishView).toContain('data-testid="quick-paste-filename"')
      expect(publishView).toContain('data-testid="quick-paste-content"')
      expect(publishView).toContain('data-testid="quick-paste-add"')
      // Preserve existing TPV0100 testids
      expect(publishView).toContain('data-testid="publish-summary-input"')
      expect(publishView).toContain('data-testid="publish-submit"')
    })

    it('ProfileTab.vue displays QuotaUsagePanel in account settings', () => {
      const profileTab = fs.readFileSync(
        path.join(repoFrontendRoot, 'src/components/settings/ProfileTab.vue'),
        'utf-8',
      )
      expect(profileTab).toContain('QuotaUsagePanel')
    })

    it('QuotaUsagePanel.vue exposes semantic quota testids and Editorial Tech styling', () => {
      const quotaPanelPath = path.join(repoFrontendRoot, 'src/components/QuotaUsagePanel.vue')
      expect(fs.existsSync(quotaPanelPath)).toBe(true)
      const panel = fs.readFileSync(quotaPanelPath, 'utf-8')
      expect(panel).toContain('data-testid="quota-usage-panel"')
      expect(panel).toContain(':data-testid="`quota-item-${item.key}`"')
      expect(panel).toContain('data-testid="quota-refresh-btn"')
    })
  })
})
