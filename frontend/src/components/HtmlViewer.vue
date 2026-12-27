<template>
  <div class="html-viewer">
    <!-- 外层 40px 不可覆盖沙箱顶栏（位于 iframe 外部，防钓鱼伪造） -->
    <div
      data-testid="sandbox-top-bar"
      class="html-sandbox-topbar"
    >
      <div class="sandbox-topbar-left">
        <span class="sandbox-badge">SANDBOX</span>
        <span class="sandbox-label">Sandboxed HTML Preview · Isolated Origin</span>
      </div>
      <a
        v-if="renderUrl"
        :href="renderUrl"
        target="_blank"
        rel="noopener noreferrer"
        data-testid="sandbox-open-raw"
        class="sandbox-open-link"
      >
        独立窗口打开 ↗
      </a>
    </div>

    <!-- 相对路径警告条 -->
    <div
      v-if="showRelativePathWarning"
      data-testid="relative-path-warning"
      class="html-warning relative-path-warning"
    >
      <span class="warning-icon">⚠️</span>
      <span class="warning-text">
        此 HTML 含 {{ unresolvedRelativePathCount }} 个未内联的本地资源引用，Recteon 将尝试自动注入。部分引用可能无法注入（如动态加载、嵌套 iframe 等）。
      </span>
      <button
        data-testid="relative-path-warning-close"
        class="warning-close"
        @click="relativePathWarningDismissed = true"
        aria-label="关闭警告"
      >
        ✕
      </button>
    </div>

    <!-- 注入跳过报表反馈条（来自服务端 /render-report 权威诊断） -->
    <div
      v-if="showInjectReportBanner"
      data-testid="inject-report-banner"
      class="html-warning inject-report-warning"
    >
      <span class="warning-icon">ℹ️</span>
      <span class="warning-text">
        已内联 {{ injectReport?.inlined ?? 0 }}/{{ injectReport?.requested ?? 0 }} 个关联文件，{{ skippedItems.length }} 个未注入（{{ skippedSummary }}）。
      </span>
      <button
        v-if="downloadPack"
        type="button"
        data-testid="inject-report-download-btn"
        class="warning-action-btn"
        @click="downloadPack()"
      >
        下载完整压缩包
      </button>
      <button
        data-testid="inject-report-close"
        class="warning-close"
        @click="injectReportDismissed = true"
        aria-label="关闭注入提示"
      >
        ✕
      </button>
    </div>

    <!-- 大文件性能警告（512KB ~ 2MB） -->
    <div
      v-if="showSizeWarning"
      data-testid="size-warning"
      class="html-warning size-warning"
    >
      <span class="warning-icon">⚡</span>
      <span class="warning-text">
        文件较大（{{ fileSizeLabel }}），渲染可能需要一点时间。
      </span>
    </div>

    <!-- 大文件手动触发（> 2MB） -->
    <div v-if="showManualRender" class="html-manual-render">
      <div class="manual-render-info">
        <span class="file-size-icon">📄</span>
        <p>文件较大（{{ fileSizeLabel }}），自动渲染已关闭以防止页面卡顿。</p>
        <button
          data-testid="manual-render-btn"
          class="btn btn-primary"
          @click="triggerManualRender"
        >
          点击渲染
        </button>
      </div>
    </div>

    <!-- iframe 容器 -->
    <div v-else class="html-frame-container">
      <div
        v-if="isLoading || props.loadingSiblings"
        data-testid="html-loading"
        class="html-loading"
      >
        <div class="loading-spinner" />
        <span>渲染中...</span>
      </div>

      <iframe
        v-if="renderUrl"
        ref="iframeRef"
        :src="renderUrl"
        sandbox="allow-scripts allow-forms"
        referrerpolicy="no-referrer"
        class="html-frame"
        @load="onIframeLoad"
        @error="onIframeError"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, inject, onMounted, onUnmounted } from 'vue'
import { HTML_VIEWER_TEST_SIZE_KEY } from './HtmlViewerTestKeys'
import { resolveFileSize } from '@/utils/file-bytes'

interface InjectSkippedItem {
  file_id: number
  filename: string | null
  path: string | null
  reason: string
  size: number | null
}

interface InjectReport {
  version: number
  requested: number
  inlined: number
  skipped: InjectSkippedItem[]
}

const props = defineProps<{
  content: string
  fileId: number
  slug: string
  siblingFileIds?: number[]
  loadingSiblings?: boolean
  file?: { size: number } | null
  downloadPack?: () => void
}>()

const emit = defineEmits<{
  'navigate-file': [fileId: number]
}>()

const iframeRef = ref<HTMLIFrameElement | null>(null)

// ── 文件大小阈值 ──────────────────────────────────────────────────────────
const SIZE_WARN  = 512 * 1024
const SIZE_BLOCK = 2 * 1024 * 1024

const testContentSize = inject<number | null>(HTML_VIEWER_TEST_SIZE_KEY, null)

const contentSize = computed(() => {
  if (testContentSize !== null && testContentSize !== undefined) return testContentSize
  return resolveFileSize(props.file, props.content)
})

const fileSizeLabel = computed(() => {
  const size = contentSize.value
  if (size >= SIZE_BLOCK) return `${(size / (1024 * 1024)).toFixed(1)} MB`
  return `${(size / 1024).toFixed(0)} KB`
})

// ── 大文件策略 ────────────────────────────────────────────────────────────
const showSizeWarning   = computed(() => contentSize.value >= SIZE_WARN && contentSize.value < SIZE_BLOCK)
const isBlockedBySize   = computed(() => contentSize.value >= SIZE_BLOCK)
const manuallyTriggered = ref(false)
const showManualRender  = computed(() => isBlockedBySize.value && !manuallyTriggered.value)

function triggerManualRender() {
  manuallyTriggered.value = true
  isLoading.value = true
}

// ── 相对路径检测 ─────────────────────────────────────────────────────────
const relativePathWarningCount = ref(0)
const relativePathWarningDismissed = ref(false)

watch(() => props.content, () => {
  relativePathWarningDismissed.value = false
})

const unresolvedRelativePathCount = computed(() => {
  if (injectReport.value !== null) {
    return Math.max(0, relativePathWarningCount.value - injectReport.value.inlined)
  }
  return relativePathWarningCount.value
})

const showRelativePathWarning = computed(() =>
  unresolvedRelativePathCount.value > 0 && !relativePathWarningDismissed.value
)

// ── 服务端权威注入报表与跨文件导航通道 ──────────────────────────────────
const injectReport = ref<InjectReport | null>(null)
const injectReportDismissed = ref(false)
let reportAbortController: AbortController | null = null
let reportRequestSeq = 0

const skippedItems = computed(() => injectReport.value?.skipped ?? [])
const showInjectReportBanner = computed(() =>
  skippedItems.value.length > 0 && !injectReportDismissed.value
)

const REASON_LABELS: Record<string, string> = {
  count_limit: '超过文件数量上限',
  file_too_large: '单文件体积超限',
  binary_too_large: '二进制资源超限',
  total_budget: '总注入预算超限',
  not_found: '文件不存在',
  not_injectable: '未直接引用/不支持内联',
}

const skippedSummary = computed(() => {
  const items = skippedItems.value
  const preview = items.slice(0, 3).map(item => {
    const name = item.filename || item.path || `#${item.file_id}`
    const reason = REASON_LABELS[item.reason] || item.reason
    return `${name}: ${reason}`
  })
  if (items.length > 3) {
    preview.push(`等 ${items.length} 项`)
  }
  return preview.join('；')
})

function handleIframeMessage(event: MessageEvent) {
  const frameWin = iframeRef.value?.contentWindow
  if (!frameWin || event.source !== frameWin || event.origin !== 'null') return
  const data = event.data
  if (!data || typeof data !== 'object') return

  // Only allow allowlisted sibling file navigation from the sandboxed iframe.
  // Never trust untrusted iframe messages for server-side injection diagnostics.
  if (data.type === 'recteon:navigate-file' && typeof data.fileId === 'number') {
    if (props.siblingFileIds?.includes(data.fileId)) {
      emit('navigate-file', data.fileId)
    }
  }
}

onMounted(() => {
  window.addEventListener('message', handleIframeMessage)
})

onUnmounted(() => {
  window.removeEventListener('message', handleIframeMessage)
  reportAbortController?.abort()
  reportAbortController = null
})

function countRelativePaths(html: string): number {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  const attrs = [
    ...Array.from(doc.querySelectorAll('[href]')).map(el => el.getAttribute('href') ?? ''),
    ...Array.from(doc.querySelectorAll('[src]')).map(el => el.getAttribute('src') ?? ''),
  ]
  return attrs.filter(a => {
    const trimmed = a.trim()
    if (!trimmed) return false
    if (/^(https?:\/\/|data:|blob:|mailto:|tel:)/.test(trimmed)) return false
    if (trimmed.startsWith('//')) return false
    if (trimmed.startsWith('#')) return false
    if (trimmed.startsWith('/')) return false
    return true
  }).length
}

function getCurrentShareToken(): string | null {
  if (typeof window === 'undefined') return null
  return new URLSearchParams(window.location.search).get('share')
}

// ── renderUrl & renderReportUrl ───────────────────────────────────────────
const renderUrl = computed(() => {
  if (!props.content || !props.fileId || !props.slug) return null
  if (props.loadingSiblings) return null
  if (isBlockedBySize.value && !manuallyTriggered.value) return null
  const params = new URLSearchParams()
  if (props.siblingFileIds && props.siblingFileIds.length > 0) {
    params.set('inject', 'auto')
  }
  const share = getCurrentShareToken()
  if (share) {
    params.set('share', share)
  }
  const qs = params.toString()
  return `/api/v1/entries/${props.slug}/files/${props.fileId}/render${qs ? `?${qs}` : ''}`
})

const renderReportUrl = computed(() => {
  if (!renderUrl.value) return null
  if (!props.siblingFileIds || props.siblingFileIds.length === 0) return null
  const params = new URLSearchParams({ inject: 'auto' })
  const share = getCurrentShareToken()
  if (share) {
    params.set('share', share)
  }
  return `/api/v1/entries/${props.slug}/files/${props.fileId}/render-report?${params.toString()}`
})

async function fetchRenderReport(url: string | null) {
  reportAbortController?.abort()
  reportAbortController = null
  const seq = ++reportRequestSeq
  injectReport.value = null

  if (!url || typeof fetch !== 'function') {
    return
  }

  const controller = new AbortController()
  reportAbortController = controller
  try {
    const resp = await fetch(url, {
      credentials: 'same-origin',
      signal: controller.signal,
    })
    if (seq !== reportRequestSeq || !resp.ok) return
    const data = await resp.json()
    if (seq !== reportRequestSeq) return
    if (data && typeof data === 'object' && Array.isArray(data.skipped)) {
      injectReport.value = data as InjectReport
      injectReportDismissed.value = false
    }
  } catch {
    // Ignore aborted or offline report fetch errors; rendering remains intact.
  }
}

// ── iframe 加载状态 ───────────────────────────────────────────────────────
const isLoading = ref(false)

function onIframeLoad() {
  isLoading.value = false
}

function onIframeError() {
  isLoading.value = false
}

// ── content 变更 ──────────────────────────────────────────────────────────
watch(
  () => props.content,
  (newContent) => {
    manuallyTriggered.value = false
    injectReport.value = null
    injectReportDismissed.value = false
    relativePathWarningCount.value = countRelativePaths(newContent)
    isLoading.value = true
  },
  { immediate: true }
)

// ── siblingFileIds 变更（切换到非空时重新触发加载态）─────────────────────
watch(() => props.siblingFileIds, () => {
  injectReport.value = null
  injectReportDismissed.value = false
  if (renderUrl.value) isLoading.value = true
})

// ── 服务端注入报表拉取 ────────────────────────────────────────────────────
watch(
  renderReportUrl,
  (url) => {
    void fetchRenderReport(url)
  },
  { immediate: true }
)

// ── 手动触发后启动加载态 ─────────────────────────────────────────────────
watch(manuallyTriggered, (triggered) => {
  if (triggered && renderUrl.value) isLoading.value = true
})
</script>

<style scoped>
.html-viewer {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow: hidden;
}


/* ── 外层 40px 不可覆盖沙箱顶栏 ── */
.html-sandbox-topbar {
  height: 40px;
  min-height: 40px;
  max-height: 40px;
  flex-shrink: 0;
  position: relative;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 var(--space-4);
  background: var(--bg-secondary, #f4f4f5);
  border-bottom: 1px solid var(--border-color, #e4e4e7);
  font-size: var(--font-xs, 12px);
  color: var(--text-secondary, #52525b);
  user-select: none;
}

.sandbox-topbar-left {
  display: flex;
  align-items: center;
  gap: var(--space-2, 8px);
  min-width: 0;
}

.sandbox-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  font-weight: 600;
  font-size: 11px;
  letter-spacing: 0.04em;
  background: var(--warning-bg);
  color: var(--warning-text);
}

.sandbox-label {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.sandbox-open-link {
  color: var(--text-secondary, #52525b);
  text-decoration: none;
  font-weight: 500;
  white-space: nowrap;
}

.sandbox-open-link:hover {
  color: var(--text-primary, #18181b);
  text-decoration: underline;
}

/* ── 警告条（使用项目 CSS 变量，自动跟随主题）── */
.html-warning {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-4);
  font-size: var(--font-xs);
  flex-shrink: 0;
}

.relative-path-warning {
  background: var(--warning-bg);
  border-bottom: 1px solid var(--warning-border);
  color: var(--warning-text);
}

.inject-report-warning {
  background: var(--accent-light);
  border-bottom: 1px solid var(--border-color);
  color: var(--text-secondary);
}

.warning-action-btn {
  padding: 2px 8px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-color);
  background: var(--c-surface, #fff);
  color: var(--text-primary, #18181b);
  font-size: var(--font-xs);
  cursor: pointer;
  white-space: nowrap;
  flex-shrink: 0;
}

.warning-action-btn:hover {
  opacity: 0.9;
}

.size-warning {
  background: var(--accent-light);
  border-bottom: 1px solid var(--border-color);
  color: var(--text-secondary);
}

.warning-icon {
  flex-shrink: 0;
}

.warning-text {
  flex: 1;
}

.warning-close {
  background: none;
  border: none;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: var(--radius-sm);
  color: inherit;
  opacity: 0.7;
  flex-shrink: 0;
  transition: opacity var(--transition-fast);
}

.warning-close:hover {
  opacity: 1;
  background: rgba(0, 0, 0, 0.08);
}

/* ── 手动触发区 ── */
.html-manual-render {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}

.manual-render-info {
  text-align: center;
  color: var(--text-secondary);
}

.file-size-icon {
  font-size: 48px;
  display: block;
  margin-bottom: var(--space-3);
}

.manual-render-info p {
  margin-bottom: var(--space-4);
  font-size: var(--font-sm);
}

/* ── iframe 容器 ── */
.html-frame-container {
  flex: 1;
  position: relative;
  overflow: hidden;
}

.html-loading {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--space-3);
  background: var(--bg-primary);
  color: var(--text-secondary);
  font-size: var(--font-sm);
  z-index: 1;
}

.loading-spinner {
  width: 24px;
  height: 24px;
  border: 2px solid var(--border-color);
  border-top-color: var(--accent-color);
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

.html-frame {
  width: 100%;
  height: 100%;
  border: none;
  display: block;
  background: transparent;
  overflow: auto;
}
</style>
