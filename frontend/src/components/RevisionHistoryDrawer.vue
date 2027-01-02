<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="rev-drawer-backdrop"
      data-testid="revision-history-backdrop"
      @click.self="close"
    >
      <div
        class="rev-drawer-panel"
        data-testid="revision-history-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="revision-history-title"
        @keydown.escape="close"
      >
        <div class="rev-drawer-header">
          <div>
            <h2 id="revision-history-title" class="rev-drawer-title">版本历史</h2>
            <p class="rev-drawer-subtitle">
              当前最新：v{{ headVersion }}
              <span v-if="visibleFromVersion > 1"> · 仅展示 v{{ visibleFromVersion }} 及之后的版本</span>
            </p>
          </div>
          <button
            type="button"
            class="rev-close-btn"
            aria-label="Close revision history"
            data-testid="revision-history-close-btn"
            @click="close"
          >
            <XIcon :size="18" />
          </button>
        </div>

        <div class="rev-drawer-body">
          <div v-if="error" class="rev-error" data-testid="revision-history-error" role="alert">
            {{ error }}
          </div>
          <div v-if="restoreError" class="rev-error" data-testid="revision-restore-error" role="alert">
            {{ restoreError }}
          </div>

          <div v-if="loading && items.length === 0" class="rev-state">加载版本历史中…</div>
          <div v-else-if="!loading && items.length === 0 && !error" class="rev-state">
            暂无可查看的历史版本。
          </div>

          <ul v-else class="rev-list" data-testid="revision-history-list">
            <li
              v-for="rev in items"
              :key="rev.version"
              class="rev-item"
              :class="{ current: rev.version === currentVersion }"
              :data-testid="`revision-item-${rev.version}`"
            >
              <div class="rev-item-head">
                <span class="rev-version-tag">v{{ rev.version }}</span>
                <span v-if="rev.version === headVersion" class="rev-badge latest">最新</span>
                <span v-if="rev.restored_from_version != null" class="rev-badge restored">
                  恢复自 v{{ rev.restored_from_version }}
                </span>
                <span class="rev-meta">
                  {{ rev.author ? `@${rev.author}` : 'system' }} · {{ rev.file_count }} 文件
                  <template v-if="rev.created_at"> · {{ formatDate(rev.created_at) }}</template>
                </span>
              </div>

              <p v-if="rev.message || rev.change_summary" class="rev-message">
                {{ rev.message || rev.change_summary }}
              </p>

              <div class="rev-item-actions">
                <button
                  type="button"
                  class="rev-action-btn"
                  :data-testid="`revision-view-btn-${rev.version}`"
                  @click="$emit('select-version', rev.version); close()"
                >
                  查看此版本
                </button>
                <button
                  type="button"
                  class="rev-action-btn"
                  :data-testid="`revision-copy-btn-${rev.version}`"
                  @click="copyPinnedLink(rev)"
                >
                  {{ copiedVersion === rev.version ? '已复制链接' : '复制固定链接' }}
                </button>
                <button
                  v-if="canRestore && rev.version !== headVersion"
                  type="button"
                  class="rev-action-btn restore"
                  :disabled="restoringVersion !== null"
                  :data-testid="`revision-restore-btn-${rev.version}`"
                  @click="requestRestore(rev.version)"
                >
                  {{ restoringVersion === rev.version ? '恢复中…' : '恢复为新版' }}
                </button>
              </div>
              <div
                v-if="pendingRestoreVersion === rev.version"
                class="rev-restore-confirm"
                :data-testid="`revision-restore-confirm-${rev.version}`"
                role="region"
                aria-label="确认恢复版本与可见范围"
              >
                <p class="rev-restore-confirm-text">
                  确认将 v{{ rev.version }} 恢复为新版本（基于 v{{ headVersion }}）？历史版本不会被覆盖，但该版本内容将向当前可见受众暴露。
                </p>
                <div class="rev-restore-confirm-actions">
                  <button
                    type="button"
                    class="rev-action-btn"
                    :data-testid="`revision-restore-cancel-${rev.version}`"
                    @click="pendingRestoreVersion = null"
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    class="rev-action-btn restore"
                    :disabled="restoringVersion !== null"
                    :data-testid="`revision-restore-confirm-btn-${rev.version}`"
                    @click="restoreVersion(rev.version)"
                  >
                    {{ restoringVersion === rev.version ? '恢复中…' : '确认暴露并恢复' }}
                  </button>
                </div>
              </div>
            </li>
          </ul>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { X as XIcon } from 'lucide-vue-next'
import { api, extractApiErrorMessage } from '@/api/client'
import type { CreateRevisionResponse, RevisionSummary } from '@/types'

const props = withDefaults(defineProps<{
  open?: boolean
  slug: string
  entryUid?: string | null
  headVersion?: number
  currentVersion?: number
  audienceGeneration?: number
  canRestore?: boolean
}>(), {
  open: false,
  entryUid: null,
  headVersion: 0,
  currentVersion: 0,
  audienceGeneration: 1,
  canRestore: false,
})

const emit = defineEmits<{
  'update:open': [value: boolean]
  'select-version': [version: number]
  'restored': [result: CreateRevisionResponse]
}>()

const items = ref<RevisionSummary[]>([])
const visibleFromVersion = ref(1)
const loading = ref(false)
const error = ref<string | null>(null)
const restoreError = ref<string | null>(null)
const restoringVersion = ref<number | null>(null)
const pendingRestoreVersion = ref<number | null>(null)
const copiedVersion = ref<number | null>(null)

function requestRestore(targetVersion: number): void {
  restoreError.value = null
  pendingRestoreVersion.value = targetVersion
}

function close(): void {
  emit('update:open', false)
}

function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleString()
  } catch {
    return iso
  }
}

async function loadHistory(): Promise<void> {
  if (!props.slug) return
  loading.value = true
  error.value = null
  restoreError.value = null
  pendingRestoreVersion.value = null
  try {
    const res = await api.listRevisions(props.slug, { limit: 100, offset: 0 })
    items.value = res.items ?? []
    visibleFromVersion.value = res.visible_from_version ?? 1
  } catch (err: unknown) {
    items.value = []
    error.value = extractApiErrorMessage(err)
  } finally {
    loading.value = false
  }
}

watch(() => props.open, (isOpen) => {
  if (isOpen) loadHistory()
}, { immediate: true })

async function copyPinnedLink(rev: RevisionSummary): Promise<void> {
  const uid = rev.entry_uid ?? props.entryUid
  if (!uid) return
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  const url = `${origin}/r/${uid}/${rev.version}`
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(url)
    }
  } catch {
    // ignore clipboard errors
  }
  copiedVersion.value = rev.version
  setTimeout(() => {
    if (copiedVersion.value === rev.version) copiedVersion.value = null
  }, 2000)
}

async function restoreVersion(targetVersion: number): Promise<void> {
  restoreError.value = null
  restoringVersion.value = targetVersion
  try {
    const result = await api.createRevision(
      props.slug,
      {
        base_version: props.headVersion,
        expected_version: props.headVersion,
        entry_uid: props.entryUid ?? undefined,
        audience_generation: props.audienceGeneration,
        restore_from_version: targetVersion,
        message: `Restore v${targetVersion} as new revision`,
      },
      {
        ifMatch: props.headVersion > 0 ? `"v${props.headVersion}"` : undefined,
      },
    )
    pendingRestoreVersion.value = null
    emit('restored', result)
    await loadHistory()
    close()
  } catch (err: unknown) {
    restoreError.value = extractApiErrorMessage(err)
  } finally {
    restoringVersion.value = null
  }
}
</script>

<style scoped>
.rev-drawer-backdrop { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.45); display: flex; justify-content: flex-end; z-index: var(--z-modal, 100); }
.rev-drawer-panel { width: min(460px, 100vw); height: 100%; background: var(--c-surface); border-left: 1px solid var(--c-border); display: flex; flex-direction: column; box-shadow: -8px 0 30px rgba(0, 0, 0, 0.2); }
.rev-drawer-header { display: flex; align-items: flex-start; justify-content: space-between; padding: var(--space-4); border-bottom: 1px solid var(--c-border); }
.rev-drawer-title { margin: 0; font-size: 16px; font-weight: 600; color: var(--c-text); }
.rev-drawer-subtitle { margin: 4px 0 0; font-size: 12px; color: var(--c-text-secondary); }
.rev-close-btn { background: none; border: none; color: var(--c-text-secondary); cursor: pointer; padding: 4px; border-radius: 4px; }
.rev-close-btn:hover { background: var(--c-surface-lower); color: var(--c-text); }
.rev-drawer-body { flex: 1; overflow-y: auto; padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.rev-state { font-size: 13px; color: var(--c-text-tertiary); text-align: center; padding: var(--space-6) 0; }
.rev-error { padding: 10px 12px; border-radius: var(--radius-md); background: var(--c-error-surface); color: var(--c-error); font-size: 12px; }
.rev-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-3); }
.rev-item { border: 1px solid var(--c-border); border-radius: var(--radius-md); padding: var(--space-3); display: flex; flex-direction: column; gap: 6px; background: var(--c-surface-lower); }
.rev-item.current { border-color: var(--c-accent); }
.rev-item-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.rev-version-tag { font-family: var(--font-mono); font-weight: 600; font-size: 12px; color: var(--c-text); }
.rev-badge { font-size: 10px; padding: 1px 6px; border-radius: 999px; }
.rev-badge.latest { background: var(--c-accent-surface); color: var(--c-accent); }
.rev-badge.restored { background: var(--c-warning-surface); color: var(--c-warning); }
.rev-meta { font-size: 11px; color: var(--c-text-tertiary); }
.rev-message { margin: 0; font-size: 12px; color: var(--c-text-secondary); }
.rev-item-actions { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 2px; }
.rev-action-btn { font-size: 11px; padding: 3px 8px; border: 1px solid var(--c-border); border-radius: 4px; background: var(--c-surface); color: var(--c-text-secondary); cursor: pointer; }
.rev-action-btn:hover:not(:disabled) { color: var(--c-text); border-color: var(--c-border-strong); }
.rev-action-btn.restore { border-color: var(--c-warning); color: var(--c-warning); }
.rev-restore-confirm { margin-top: 6px; padding: 8px 10px; border: 1px solid var(--c-warning); border-radius: var(--radius-md); background: var(--c-warning-surface); display: flex; flex-direction: column; gap: 6px; }
.rev-restore-confirm-text { margin: 0; font-size: 11px; color: var(--c-text); line-height: 1.45; }
.rev-restore-confirm-actions { display: flex; justify-content: flex-end; gap: 6px; }
.rev-action-btn:disabled { opacity: 0.6; cursor: not-allowed; }
</style>
