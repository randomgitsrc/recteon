import { computed, ref } from 'vue'
import { api } from '@/api/client'
import type { UserQuota } from '@/types'

export type QuotaStatus = 'ok' | 'warning' | 'exceeded'

export interface QuotaMetricItem {
  key: 'entries' | 'files' | 'storage'
  label: string
  used: number
  max: number
  usedDisplay: string
  maxDisplay: string
  percent: number
  unlimited: boolean
  status: QuotaStatus
}

export function formatQuotaBytes(bytes: number): string {
  const safe = Math.max(0, Number.isFinite(bytes) ? bytes : 0)
  if (safe < 1024) return `${safe} B`
  const kb = safe / 1024
  if (kb < 1024) return `${kb.toFixed(1)} KB`
  const mb = kb / 1024
  if (mb < 1024) return `${mb.toFixed(1)} MB`
  const gb = mb / 1024
  return `${gb.toFixed(2)} GB`
}

export function computeQuotaMetric(
  label: string,
  used: number,
  max: number,
  formatter?: (value: number) => string,
): Omit<QuotaMetricItem, 'key'> {
  const safeUsed = Math.max(0, Number.isFinite(used) ? used : 0)
  const safeMax = Math.max(0, Number.isFinite(max) ? max : 0)
  const format = formatter ?? ((v: number) => String(v))

  if (safeMax === 0) {
    return {
      label,
      used: safeUsed,
      max: 0,
      usedDisplay: format(safeUsed),
      maxDisplay: 'Unlimited',
      percent: 0,
      unlimited: true,
      status: 'ok',
    }
  }

  const rawPercent = (safeUsed / safeMax) * 100
  const percent = Math.min(100, Math.round(rawPercent))
  let status: QuotaStatus = 'ok'
  if (rawPercent >= 100) {
    status = 'exceeded'
  } else if (rawPercent >= 80) {
    status = 'warning'
  }

  return {
    label,
    used: safeUsed,
    max: safeMax,
    usedDisplay: format(safeUsed),
    maxDisplay: format(safeMax),
    percent,
    unlimited: false,
    status,
  }
}

export function buildQuotaMetrics(quota: UserQuota): QuotaMetricItem[] {
  return [
    {
      key: 'entries',
      ...computeQuotaMetric('Entries', quota.usedEntries, quota.maxEntries),
    },
    {
      key: 'files',
      ...computeQuotaMetric('Files', quota.usedFiles, quota.maxFiles),
    },
    {
      key: 'storage',
      ...computeQuotaMetric('Storage', quota.usedStorageBytes, quota.maxStorageBytes, formatQuotaBytes),
    },
  ]
}

export function useQuotaUsage() {
  const quota = ref<UserQuota | null>(null)
  const loading = ref(false)
  const error = ref('')

  const metrics = computed<QuotaMetricItem[]>(() => {
    if (!quota.value) return []
    return buildQuotaMetrics(quota.value)
  })

  const hasWarning = computed(() =>
    metrics.value.some((m) => m.status === 'warning' || m.status === 'exceeded'),
  )

  const hasExceeded = computed(() =>
    metrics.value.some((m) => m.status === 'exceeded'),
  )

  async function fetchQuota(): Promise<void> {
    loading.value = true
    error.value = ''
    try {
      quota.value = await api.getQuota()
    } catch {
      error.value = '配额信息暂时不可用'
    } finally {
      loading.value = false
    }
  }

  return {
    quota,
    loading,
    error,
    metrics,
    hasWarning,
    hasExceeded,
    fetchQuota,
  }
}
