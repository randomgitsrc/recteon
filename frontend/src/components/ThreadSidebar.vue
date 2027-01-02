<template>
  <aside
    v-if="open"
    class="thread-sidebar"
    :class="{ 'is-mobile-sheet': isMobile }"
    data-testid="thread-sidebar"
    aria-label="批注讨论侧栏"
  >
    <div class="sidebar-header">
      <div class="sidebar-title-group">
        <h2 class="sidebar-title">批注</h2>
        <span class="sidebar-count" data-testid="thread-count">{{ threads.length }}</span>
      </div>
      <div class="sidebar-header-actions">
        <button
          type="button"
          class="header-action-btn primary"
          data-testid="new-thread-btn"
          @click="composerOpen = !composerOpen"
        >
          {{ composerOpen ? '收起' : '新建' }}
        </button>
        <button
          type="button"
          class="header-action-btn"
          data-testid="refresh-threads-btn"
          :disabled="loading"
          aria-label="刷新批注"
          @click="fetchThreads({ resetCursor: false })"
        >
          刷新
        </button>
        <button
          type="button"
          class="header-action-btn"
          data-testid="close-thread-sidebar-btn"
          aria-label="关闭批注栏"
          @click="$emit('update:open', false)"
        >
          ×
        </button>
      </div>
    </div>

    <div class="filter-tabs" role="tablist" aria-label="批注筛选">
      <button
        type="button"
        role="tab"
        class="filter-tab"
        :class="{ active: activeFilter === 'open' }"
        :aria-selected="activeFilter === 'open'"
        data-testid="thread-filter-open"
        @click="selectFilter('open')"
      >
        待解决
      </button>
      <button
        type="button"
        role="tab"
        class="filter-tab"
        :class="{ active: activeFilter === 'current' }"
        :aria-selected="activeFilter === 'current'"
        data-testid="thread-filter-current"
        @click="selectFilter('current')"
      >
        当前版本
      </button>
      <button
        type="button"
        role="tab"
        class="filter-tab"
        :class="{ active: activeFilter === 'resolved' }"
        :aria-selected="activeFilter === 'resolved'"
        data-testid="thread-filter-resolved"
        @click="selectFilter('resolved')"
      >
        已解决
      </button>
      <button
        type="button"
        role="tab"
        class="filter-tab"
        :class="{ active: activeFilter === 'all' }"
        :aria-selected="activeFilter === 'all'"
        data-testid="thread-filter-all"
        @click="selectFilter('all')"
      >
        全部
      </button>
    </div>

    <div
      v-if="cursorExpiredNotice"
      class="cursor-expired-banner"
      data-testid="cursor-expired-banner"
      role="alert"
    >
      <span>{{ cursorExpiredNotice }}</span>
      <button
        type="button"
        class="resync-btn"
        data-testid="cursor-resync-btn"
        @click="fetchThreads({ resetCursor: true })"
      >
        重新同步
      </button>
    </div>

    <ThreadComposer
      v-if="composerOpen"
      :target-version="effectiveVersion"
      :file-paths="filePaths"
      :default-file-path="activeFilePath"
      :image-url="activeImageUrl"
      :file-image-urls="fileImageUrls"
      :preset-anchor="composerPreset"
      :submitting="creating"
      @submit="handleCreateThread"
      @cancel="composerOpen = false"
    />

    <div class="sidebar-body">
      <div v-if="loading && threads.length === 0" class="sidebar-state" data-testid="threads-loading">
        加载批注中…
      </div>
      <div v-else-if="errorMessage" class="sidebar-state error" data-testid="threads-error">
        {{ errorMessage }}
      </div>
      <div v-else-if="threads.length === 0" class="sidebar-state" data-testid="threads-empty">
        暂无批注
      </div>

      <article
        v-for="thread in threads"
        :key="thread.id"
        class="thread-card"
        :class="{ resolved: thread.status === 'resolved' }"
        :data-testid="`thread-card-${thread.id}`"
      >
        <header class="thread-card-header">
          <div class="thread-badges">
            <span class="badge anchor-badge" :data-testid="`anchor-type-${thread.id}`">
              {{ anchorTypeLabel(thread.anchor_type) }}
            </span>
            <span class="badge version-badge" :data-testid="`target-version-${thread.id}`">
              v{{ thread.target_version }}
            </span>
            <span
              class="badge staleness-badge"
              :class="`state-${thread.anchor_state}`"
              :data-testid="`anchor-state-${thread.id}`"
            >
              {{ stalenessLabel(thread.anchor_state) }}
            </span>
          </div>
          <div class="thread-header-actions">
            <button
              v-if="thread.file_path"
              type="button"
              class="view-original-btn focus-thread-btn"
              :data-testid="`focus-thread-${thread.id}`"
              @click="$emit('focus-thread', thread)"
            >
              定位
            </button>
            <button
              v-if="thread.anchor_state !== 'unchanged'"
              type="button"
              class="view-original-btn"
              :data-testid="`view-original-${thread.id}`"
              @click="$emit('select-version', thread.target_version)"
            >
              查看原版
            </button>
          </div>
        </header>

        <div v-if="thread.file_path || anchorRangeSummary(thread)" class="thread-anchor-meta">
          <span v-if="thread.file_path" class="anchor-file">{{ thread.file_path }}</span>
          <span v-if="anchorRangeSummary(thread)" class="anchor-detail">{{ anchorRangeSummary(thread) }}</span>
        </div>

        <ul class="event-list">
          <li
            v-for="ev in thread.events ?? []"
            :key="ev.id"
            class="event-item"
            :data-testid="`thread-event-${ev.id}`"
          >
            <div class="event-meta">
              <span class="event-author">{{ ev.author || '匿名' }}</span>
              <span class="event-type">{{ ev.event_type }}</span>
              <span
                v-if="ev.attachment_ref"
                class="link-only-badge"
                :data-testid="`link-only-badge-${ev.id}`"
              >{{ isPrivateEntryAttachment(ev.attachment_ref) ? '私有截图引用' : '仅引用' }}</span>
            </div>
            <!-- Security: strictly render untrusted content as plain text, NEVER v-html -->
            <p
              v-if="ev.body || ev.body_safe"
              class="event-body"
              :data-testid="`event-body-${ev.id}`"
            >{{ ev.body ?? ev.body_safe }}</p>
            <a
              v-if="ev.attachment_ref && isSafeHref(ev.attachment_ref)"
              :href="ev.attachment_ref"
              target="_blank"
              rel="noopener noreferrer"
              class="attachment-link"
              :data-testid="`attachment-link-${ev.id}`"
            >
              {{ ev.attachment_ref }}
            </a>
          </li>
        </ul>

        <footer class="thread-actions">
          <div class="reply-row">
            <input
              v-model="replyDrafts[thread.id]"
              type="text"
              class="reply-input"
              placeholder="回复…"
              :data-testid="`reply-input-${thread.id}`"
              @keyup.enter="handleReply(thread)"
            />
            <button
              type="button"
              class="action-btn"
              :disabled="busyThreadId === thread.id"
              :data-testid="`reply-submit-${thread.id}`"
              @click="handleReply(thread)"
            >
              回复
            </button>
          </div>
          <div class="status-actions">
            <button
              v-if="thread.status === 'open'"
              type="button"
              class="action-btn resolve-btn"
              :disabled="busyThreadId === thread.id"
              :data-testid="`resolve-btn-${thread.id}`"
              @click="handleToggleStatus(thread, 'resolve')"
            >
              解决
            </button>
            <button
              v-else
              type="button"
              class="action-btn reopen-btn"
              :disabled="busyThreadId === thread.id"
              :data-testid="`reopen-btn-${thread.id}`"
              @click="handleToggleStatus(thread, 'reopen')"
            >
              重开
            </button>
          </div>
        </footer>
      </article>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { api } from '@/api/client'
import ThreadComposer from '@/components/ThreadComposer.vue'
import type {
  CreateThreadRequest,
  EntryThread,
  ThreadAnchorState,
} from '@/types'

type FilterMode = 'open' | 'current' | 'resolved' | 'all'

const props = withDefaults(defineProps<{
  open: boolean
  slug: string
  headVersion?: number
  resolvedVersion?: number | null
  filePaths?: string[]
  activeFilePath?: string | null
  activeImageUrl?: string | null
  fileImageUrls?: Record<string, string>
  isMobile?: boolean
  composerPreset?: {
    nonce: number
    anchorType: 'text_line_range' | 'image_rect' | 'file' | 'entry'
    filePath?: string
    startLine?: number
    endLine?: number
  } | null
}>(), {
  headVersion: 1,
  resolvedVersion: null,
  filePaths: () => [],
  activeFilePath: null,
  activeImageUrl: null,
  fileImageUrls: () => ({}),
  isMobile: false,
  composerPreset: null,
})

defineEmits<{
  'update:open': [value: boolean]
  'select-version': [version: number]
  'focus-thread': [thread: EntryThread]
}>()

const activeFilter = ref<FilterMode>('open')
const threads = ref<EntryThread[]>([])
const loading = ref(false)
const creating = ref(false)
const busyThreadId = ref<number | null>(null)
const errorMessage = ref<string | null>(null)
const cursorExpiredNotice = ref<string | null>(null)
const nextCursor = ref<string | null>(null)
const composerOpen = ref(false)
const replyDrafts = reactive<Record<number, string>>({})

const effectiveVersion = computed(() => {
  if (props.resolvedVersion != null && props.resolvedVersion > 0) return props.resolvedVersion
  return props.headVersion > 0 ? props.headVersion : 1
})

const UNSAFE_SCHEME_RE = /^\s*(javascript|vbscript|data)\s*:/i
const WHITESPACE_OR_CTRL_RE = /[\x00-\x20\x7f]/

const PRIVATE_ENTRY_FILE_RE = /^\/api\/v1\/entries\/[^/]+\/files\/\d+\/content$/

function isPrivateEntryAttachment(raw: string): boolean {
  return PRIVATE_ENTRY_FILE_RE.test(raw.trim())
}

function isSafeHref(raw: string): boolean {
  if (!raw || WHITESPACE_OR_CTRL_RE.test(raw) || UNSAFE_SCHEME_RE.test(raw)) return false
  const lower = raw.toLowerCase()
  if (lower.startsWith('https://') || lower.startsWith('http://')) return true
  if (raw.startsWith('/') && !raw.startsWith('//')) {
    const nextSlash = raw.indexOf('/', 1)
    const prefix = nextSlash !== -1 ? raw.slice(0, nextSlash) : raw
    return !prefix.includes(':')
  }
  return false
}

watch(
  () => props.composerPreset,
  (preset) => {
    if (preset) {
      composerOpen.value = true
    }
  },
  { immediate: true },
)

function anchorTypeLabel(type: EntryThread['anchor_type']): string {
  if (type === 'text_line_range') return '代码行'
  if (type === 'image_rect') return '图片框选'
  if (type === 'file') return '文件'
  return '整篇'
}

function stalenessLabel(state: ThreadAnchorState): string {
  if (state === 'unchanged') return '未变更'
  if (state === 'modified') return '已修改'
  return '已删除'
}

function anchorRangeSummary(thread: EntryThread): string {
  const anchor = thread.anchor ?? {}
  if (thread.anchor_type === 'text_line_range') {
    const s = anchor.start_line
    const e = anchor.end_line
    if (s != null && e != null) return `L${s}–L${e}`
  }
  if (thread.anchor_type === 'image_rect') {
    const x = anchor.x
    const y = anchor.y
    const w = anchor.w
    const h = anchor.h
    if (x != null && y != null && w != null && h != null) {
      return `rect(${x}, ${y}, ${w}, ${h})`
    }
  }
  return ''
}

function mergeDeltaThreads(incoming: EntryThread[]): void {
  const byId = new Map(threads.value.map(t => [t.id, t]))
  for (const item of incoming) {
    const prev = byId.get(item.id)
    if (!prev) {
      byId.set(item.id, item)
      continue
    }
    const existingEvIds = new Set((prev.events ?? []).map(ev => ev.id))
    const mergedEvents = [...(prev.events ?? [])]
    for (const ev of item.events ?? []) {
      if (!existingEvIds.has(ev.id)) {
        mergedEvents.push(ev)
      }
    }
    byId.set(item.id, { ...prev, ...item, events: mergedEvents })
  }
  let merged = Array.from(byId.values())
  if (activeFilter.value === 'open') {
    merged = merged.filter(t => t.status === 'open')
  } else if (activeFilter.value === 'resolved') {
    merged = merged.filter(t => t.status === 'resolved')
  } else if (activeFilter.value === 'current') {
    merged = merged.filter(t => t.target_version === effectiveVersion.value)
  }
  threads.value = merged
}

async function fetchThreads(options: { resetCursor: boolean; _isRetry?: boolean } = { resetCursor: true }): Promise<void> {
  if (!props.slug) return
  loading.value = true
  errorMessage.value = null

  const useCursor = !options.resetCursor && nextCursor.value ? nextCursor.value : null
  const statusParam: 'open' | 'resolved' | 'all' =
    activeFilter.value === 'current' ? 'all' : activeFilter.value
  const versionParam = activeFilter.value === 'current' ? effectiveVersion.value : undefined

  try {
    const res = await api.listThreads(props.slug, {
      status: statusParam,
      cursor: useCursor,
      version: versionParam,
      include_events: true,
    })
    nextCursor.value = res.next_cursor || null
    if (useCursor) {
      mergeDeltaThreads(res.items ?? [])
    } else {
      threads.value = res.items ?? []
    }
    if (!options._isRetry) {
      cursorExpiredNotice.value = null
    }
  } catch (err: unknown) {
    const status = (err as { response?: { status?: number; data?: { error?: string } } } | null)?.response?.status
    const errCode = (err as { response?: { data?: { error?: string } } } | null)?.response?.data?.error
    if (status === 409 && errCode === 'CURSOR_EXPIRED') {
      cursorExpiredNotice.value = '权限范围已变更，游标已过期，已自动重新同步最新快照。'
      nextCursor.value = null
      if (!options._isRetry) {
        await fetchThreads({ resetCursor: true, _isRetry: true })
        return
      }
    } else if (status === 404 || status === 403) {
      threads.value = []
      errorMessage.value = '当前权限不可查看批注'
    } else {
      errorMessage.value = '加载批注失败'
    }
  } finally {
    loading.value = false
  }
}

function selectFilter(mode: FilterMode): void {
  activeFilter.value = mode
  nextCursor.value = null
  fetchThreads({ resetCursor: true })
}

async function handleCreateThread(payload: CreateThreadRequest): Promise<void> {
  if (!props.slug) return
  creating.value = true
  errorMessage.value = null
  try {
    const idempotencyKey = `web-thread-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
    await api.createThread(props.slug, payload, { idempotencyKey })
    composerOpen.value = false
    nextCursor.value = null
    await fetchThreads({ resetCursor: true })
  } catch {
    errorMessage.value = '创建批注失败，请检查参数后重试'
  } finally {
    creating.value = false
  }
}

async function handleReply(thread: EntryThread): Promise<void> {
  const draft = (replyDrafts[thread.id] ?? '').trim()
  if (!draft) return
  busyThreadId.value = thread.id
  errorMessage.value = null
  try {
    const idempotencyKey = `web-reply-${thread.id}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
    await api.createThreadEvent(
      props.slug,
      thread.id,
      { event_type: 'reply', body: draft },
      { idempotencyKey },
    )
    replyDrafts[thread.id] = ''
    await fetchThreads({ resetCursor: true })
  } catch {
    errorMessage.value = '回复失败，请稍后重试'
  } finally {
    busyThreadId.value = null
  }
}

async function handleToggleStatus(thread: EntryThread, eventType: 'resolve' | 'reopen'): Promise<void> {
  busyThreadId.value = thread.id
  errorMessage.value = null
  try {
    const idempotencyKey = `web-${eventType}-${thread.id}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
    await api.createThreadEvent(
      props.slug,
      thread.id,
      { event_type: eventType, body: '' },
      { idempotencyKey },
    )
    await fetchThreads({ resetCursor: true })
  } catch {
    errorMessage.value = '状态更新失败，请稍后重试'
  } finally {
    busyThreadId.value = null
  }
}

watch(
  () => [props.open, props.slug] as const,
  ([isOpen]) => {
    if (isOpen && props.slug) {
      nextCursor.value = null
      fetchThreads({ resetCursor: true })
    }
  },
  { immediate: true },
)
</script>

<style scoped>
.thread-sidebar {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  width: 360px;
  max-width: 100vw;
  display: flex;
  flex-direction: column;
  background: var(--c-surface);
  border-left: 1px solid var(--c-border);
  box-shadow: -8px 0 24px rgba(0, 0, 0, 0.14);
  z-index: var(--z-drawer, 120);
}

.thread-sidebar.is-mobile-sheet {
  top: auto;
  left: 0;
  right: 0;
  bottom: 0;
  width: 100%;
  height: 78vh;
  max-height: 78vh;
  border-left: none;
  border-top: 1px solid var(--c-border);
  border-radius: 14px 14px 0 0;
  box-shadow: 0 -8px 24px rgba(0, 0, 0, 0.18);
}

.sidebar-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--c-border);
}

.sidebar-title-group {
  display: flex;
  align-items: center;
  gap: 6px;
}

.sidebar-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--c-text);
}

.sidebar-count {
  min-width: 18px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--c-surface-lower);
  color: var(--c-text-secondary);
  font-size: 11px;
  text-align: center;
  font-family: var(--font-mono);
}

.sidebar-header-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.header-action-btn {
  padding: 3px 9px;
  border: 1px solid var(--c-border);
  border-radius: 4px;
  background: var(--c-surface-lower);
  color: var(--c-text-secondary);
  font-size: 12px;
  cursor: pointer;
}

.header-action-btn.primary {
  border-color: var(--c-accent);
  background: var(--c-accent-surface);
  color: var(--c-accent);
}

.filter-tabs {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  border-bottom: 1px solid var(--c-border);
}

.filter-tab {
  padding: 8px 4px;
  border: none;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--c-text-secondary);
  font-size: 12px;
  cursor: pointer;
}

.filter-tab.active {
  color: var(--c-accent);
  border-bottom-color: var(--c-accent);
  font-weight: 600;
}

.cursor-expired-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  background: var(--c-warning-surface, rgba(217, 119, 6, 0.12));
  border-bottom: 1px solid var(--c-warning, #d97706);
  color: var(--c-warning, #b45309);
  font-size: 11px;
}

.resync-btn {
  padding: 2px 8px;
  border: 1px solid currentColor;
  border-radius: 4px;
  background: transparent;
  color: inherit;
  font-size: 11px;
  cursor: pointer;
  flex-shrink: 0;
}

.sidebar-body {
  flex: 1;
  overflow-y: auto;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sidebar-state {
  padding: 20px 12px;
  text-align: center;
  font-size: 12px;
  color: var(--c-text-tertiary);
}

.sidebar-state.error {
  color: var(--c-error, #dc2626);
}

.thread-card {
  border: 1px solid var(--c-border);
  border-radius: 8px;
  background: var(--c-surface);
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.thread-card.resolved {
  opacity: 0.8;
}

.thread-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}

.thread-badges {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 10px;
  font-family: var(--font-mono);
  background: var(--c-surface-lower);
  color: var(--c-text-secondary);
}

.staleness-badge.state-unchanged {
  color: var(--c-success, #16a34a);
}

.staleness-badge.state-modified {
  color: var(--c-warning, #b45309);
}

.staleness-badge.state-deleted {
  color: var(--c-error, #dc2626);
}

.thread-header-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.view-original-btn {
  padding: 1px 6px;
  border: 1px solid var(--c-border);
  border-radius: 4px;
  background: transparent;
  color: var(--c-accent);
  font-size: 11px;
  cursor: pointer;
}

.thread-anchor-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  font-family: var(--font-mono);
  color: var(--c-text-secondary);
  flex-wrap: wrap;
}

.event-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.event-item {
  padding: 6px 8px;
  border-radius: 5px;
  background: var(--c-surface-lower);
}

.event-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--c-text-tertiary);
}

.event-author {
  font-weight: 600;
  color: var(--c-text-secondary);
}

.link-only-badge {
  display: inline-flex;
  align-items: center;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--c-accent-surface);
  color: var(--c-accent);
  font-size: 10px;
  font-weight: 600;
}

.event-body {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--c-text);
  white-space: pre-wrap;
  word-break: break-word;
}

.attachment-link {
  display: inline-block;
  margin-top: 4px;
  font-size: 11px;
  color: var(--c-accent);
  word-break: break-all;
}

.thread-actions {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.reply-row {
  display: flex;
  gap: 6px;
}

.reply-input {
  flex: 1;
  min-width: 0;
  padding: 4px 8px;
  border: 1px solid var(--c-border);
  border-radius: 4px;
  background: var(--c-surface);
  color: var(--c-text);
  font-size: 12px;
}

.status-actions {
  display: flex;
  justify-content: flex-end;
}

.action-btn {
  padding: 3px 10px;
  border: 1px solid var(--c-border);
  border-radius: 4px;
  background: var(--c-surface-lower);
  color: var(--c-text-secondary);
  font-size: 11px;
  cursor: pointer;
}

.action-btn.resolve-btn {
  border-color: var(--c-success, #16a34a);
  color: var(--c-success, #16a34a);
}

.action-btn.reopen-btn {
  border-color: var(--c-warning, #b45309);
  color: var(--c-warning, #b45309);
}

.action-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
</style>
