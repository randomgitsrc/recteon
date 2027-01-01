<template>
  <div v-if="currentVersion > 0" class="version-bar" data-testid="version-bar">
    <div class="version-switcher">
      <button
        type="button"
        class="version-badge-btn"
        :class="{ historical: isHistorical }"
        data-testid="version-switcher-btn"
        :aria-expanded="dropdownOpen"
        aria-haspopup="listbox"
        @click="toggleDropdown"
      >
        <span data-testid="version-badge">v{{ currentVersion }}</span>
        <span class="version-label">第 {{ currentVersion }} 版</span>
        <ChevronDownIcon :size="12" />
      </button>

      <div
        v-if="dropdownOpen"
        class="version-dropdown"
        role="listbox"
        data-testid="version-dropdown"
      >
        <div v-if="loading" class="version-dropdown-state">加载版本中…</div>
        <div v-else-if="loadError" class="version-dropdown-state">
          {{ loadError }}
        </div>
        <template v-else-if="revisions.length > 0">
          <button
            v-for="rev in revisions"
            :key="rev.version"
            type="button"
            role="option"
            class="version-option"
            :class="{ active: rev.version === currentVersion }"
            :aria-selected="rev.version === currentVersion"
            :data-testid="`version-option-${rev.version}`"
            @click="selectVersion(rev.version)"
          >
            <span class="version-option-head">
              <strong>v{{ rev.version }}</strong>
              <span v-if="rev.version === headVersion" class="latest-tag">最新</span>
            </span>
            <span v-if="rev.message || rev.change_summary" class="version-option-msg">
              {{ rev.message || rev.change_summary }}
            </span>
          </button>
        </template>
        <div v-else class="version-dropdown-state">暂无可查看的历史版本</div>

        <div class="version-dropdown-footer">
          <button
            type="button"
            class="version-footer-link"
            data-testid="open-revision-history-btn"
            @click="openHistory"
          >
            查看完整历史
          </button>
        </div>
      </div>
    </div>

    <button
      v-if="entryUid && currentVersion > 0"
      type="button"
      class="version-action-btn"
      data-testid="copy-pinned-link-btn"
      :title="pinnedUrl"
      @click="copyPinnedLink"
    >
      <CheckIcon v-if="copied" :size="12" />
      <LinkIcon v-else :size="12" />
      <span>{{ copied ? '已复制链接' : '复制固定链接' }}</span>
    </button>

    <button
      v-if="canPublish"
      type="button"
      class="version-action-btn publish-rev-btn"
      data-testid="open-publish-revision-btn"
      @click="$emit('open-publish-revision')"
    >
      <GitCommitIcon :size="12" />
      <span>发布新版</span>
    </button>

    <button
      type="button"
      class="version-action-btn"
      data-testid="toggle-threads-btn"
      @click="$emit('toggle-threads')"
    >
      <MessageSquareIcon :size="12" />
      <span>批注</span>
    </button>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  ChevronDown as ChevronDownIcon,
  Link2 as LinkIcon,
  Check as CheckIcon,
  GitCommitHorizontal as GitCommitIcon,
  MessageSquare as MessageSquareIcon,
} from 'lucide-vue-next'
import { api } from '@/api/client'
import type { RevisionSummary } from '@/types'

const props = withDefaults(defineProps<{
  slug: string
  entryUid?: string | null
  headVersion?: number
  resolvedVersion?: number | null
  isHistorical?: boolean
  canPublish?: boolean
}>(), {
  entryUid: null,
  headVersion: 0,
  resolvedVersion: null,
  isHistorical: false,
  canPublish: false,
})

const emit = defineEmits<{
  'select-version': [version: number]
  'open-history': []
  'open-publish-revision': []
  'toggle-threads': []
  'copied-pinned-link': [url: string]
}>()

const dropdownOpen = ref(false)
const loading = ref(false)
const loadError = ref<string | null>(null)
const revisions = ref<RevisionSummary[]>([])
const copied = ref(false)
let copyTimer: ReturnType<typeof setTimeout> | null = null

const currentVersion = computed(() => {
  if (props.resolvedVersion != null && props.resolvedVersion > 0) return props.resolvedVersion
  return props.headVersion ?? 0
})

const pinnedUrl = computed(() => {
  if (!props.entryUid || currentVersion.value < 1) return ''
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  return `${origin}/r/${props.entryUid}/${currentVersion.value}`
})

async function fetchRevisions(): Promise<void> {
  if (!props.slug) return
  loading.value = true
  loadError.value = null
  try {
    const res = await api.listRevisions(props.slug, { limit: 50, offset: 0 })
    revisions.value = res.items ?? []
  } catch (err: unknown) {
    const status = (err as { response?: { status?: number } } | null)?.response?.status
    if (status === 404 || status === 403) {
      revisions.value = []
      loadError.value = '当前权限不可查看历史版本'
    } else {
      loadError.value = '加载版本列表失败'
    }
  } finally {
    loading.value = false
  }
}

async function toggleDropdown(): Promise<void> {
  dropdownOpen.value = !dropdownOpen.value
  if (dropdownOpen.value) {
    await fetchRevisions()
  }
}

function selectVersion(version: number): void {
  dropdownOpen.value = false
  emit('select-version', version)
}

function openHistory(): void {
  dropdownOpen.value = false
  emit('open-history')
}

async function copyPinnedLink(): Promise<void> {
  const url = pinnedUrl.value
  if (!url) return
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(url)
    }
  } catch {
    // Still emit for UI feedback/testability even if clipboard API is denied
  }
  copied.value = true
  emit('copied-pinned-link', url)
  if (copyTimer) clearTimeout(copyTimer)
  copyTimer = setTimeout(() => { copied.value = false }, 2000)
}

function handleDocumentClick(e: MouseEvent): void {
  if (!dropdownOpen.value) return
  const target = e.target as HTMLElement | null
  if (target && !target.closest('.version-switcher')) {
    dropdownOpen.value = false
  }
}

onMounted(() => {
  document.addEventListener('click', handleDocumentClick)
})
onBeforeUnmount(() => {
  document.removeEventListener('click', handleDocumentClick)
  if (copyTimer) clearTimeout(copyTimer)
})
</script>

<style scoped>
.version-bar { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.version-switcher { position: relative; display: inline-flex; }
.version-badge-btn { display: inline-flex; align-items: center; gap: 4px; padding: 1px 7px; border: 1px solid var(--c-border); border-radius: 4px; background: var(--c-surface-lower); color: var(--c-text-secondary); font-size: 11px; font-family: var(--font-mono); cursor: pointer; }
.version-badge-btn:hover { color: var(--c-text); border-color: var(--c-border-strong); }
.version-badge-btn.historical { border-color: var(--c-warning); color: var(--c-warning); background: var(--c-warning-surface); }
.version-label { font-family: inherit; }
.version-dropdown { position: absolute; top: calc(100% + 4px); left: 0; min-width: 240px; max-width: 320px; max-height: 320px; overflow-y: auto; background: var(--c-surface); border: 1px solid var(--c-border); border-radius: var(--radius-md); box-shadow: 0 8px 24px rgba(0, 0, 0, 0.16); z-index: var(--z-dropdown, 50); padding: 4px; }
.version-dropdown-state { padding: 10px 12px; font-size: 12px; color: var(--c-text-tertiary); }
.version-option { width: 100%; display: flex; flex-direction: column; align-items: flex-start; gap: 2px; padding: 7px 10px; border: none; border-radius: 4px; background: transparent; color: var(--c-text); font-size: 12px; text-align: left; cursor: pointer; }
.version-option:hover { background: var(--c-surface-lower); }
.version-option.active { background: var(--c-accent-surface); color: var(--c-accent); }
.version-option-head { display: inline-flex; align-items: center; gap: 6px; font-family: var(--font-mono); }
.latest-tag { font-size: 10px; padding: 0 5px; border-radius: 999px; background: var(--c-accent-surface); color: var(--c-accent); font-family: inherit; }
.version-option-msg { font-size: 11px; color: var(--c-text-secondary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%; }
.version-dropdown-footer { border-top: 1px solid var(--c-border); margin-top: 4px; padding-top: 4px; }
.version-footer-link { width: 100%; padding: 6px 10px; border: none; border-radius: 4px; background: transparent; color: var(--c-accent); font-size: 12px; text-align: center; cursor: pointer; }
.version-footer-link:hover { background: var(--c-surface-lower); }
.version-action-btn { display: inline-flex; align-items: center; gap: 4px; padding: 1px 7px; border: 1px solid var(--c-border); border-radius: 4px; background: var(--c-surface-lower); color: var(--c-text-secondary); font-size: 11px; cursor: pointer; }
.version-action-btn:hover { color: var(--c-text); border-color: var(--c-border-strong); }
.publish-rev-btn { border-color: var(--c-accent); color: var(--c-accent); background: var(--c-accent-surface); }
</style>
