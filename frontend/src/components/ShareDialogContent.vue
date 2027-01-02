<template>
  <div class="share-content">
    <div v-if="currentView === 'list'" class="list-view">
      <div class="share-header">
        <span class="share-title">{{ canManageLinks ? 'Share Links' : 'Share' }}</span>
        <button class="share-close-btn" @click="emitClose" aria-label="Close">
          <XIcon :size="18" />
        </button>
      </div>

      <template v-if="canManageLinks">
        <div v-if="shareStore.loading" class="share-loading">
          <span class="loading-spinner"></span>
          <span>Loading...</span>
        </div>

        <template v-else>
          <div v-if="activeShares.length === 0 && expiredShares.length === 0" class="share-empty">
            <span>No active share links</span>
            <p v-if="isExpired" class="share-expired-hint" data-testid="share-expired-hint">
              This entry has expired — extend expiry to create new share links.
            </p>
            <button
              class="create-share-btn"
              :disabled="isExpired"
              @click="currentView = 'create'"
            >
              Create share link
            </button>
          </div>

          <template v-else>
            <div class="share-links">
              <div
                v-for="share in activeShares"
                :key="share.id"
                class="share-link-row"
                :class="{ 'new-link': newlyCreatedId === share.id }"
              >
                <div class="link-url-row">
                  <div class="link-url-container" :title="displayUrl(share)">
                    <span class="share-url">{{ displayUrl(share) }}</span>
                  </div>
                  <button
                    class="copy-btn"
                    :class="{ copied: copiedId === share.id }"
                    @click="copyUrl(share)"
                    aria-label="Copy link"
                  >
                    <CheckIcon v-if="copiedId === share.id" :size="14" class="copy-success" />
                    <CopyIcon v-else :size="14" />
                  </button>
                </div>
                <div class="link-meta">
                  <span class="share-status">
                    <span v-if="share.pinned_version != null" class="share-pin-badge" :data-testid="`share-pinned-badge-${share.id}`">Pinned v{{ share.pinned_version }}</span>
                    {{ statusText(share) }}
                  </span>
                  <button class="revoke-btn" @click="revokeShare(share.id)">Revoke</button>
                </div>
              </div>
            </div>

            <div v-if="expiredShares.length > 0" class="expired-links-section">
              <button class="expired-toggle" @click="expiredExpanded = !expiredExpanded">
                <ChevronRightIcon :size="14" :class="{ expanded: expiredExpanded }" />
                Expired links ({{ expiredShares.length }})
              </button>
              <div v-if="expiredExpanded" class="expired-list">
                <div
                  v-for="share in expiredShares"
                  :key="share.id"
                  class="share-link-row expired"
                >
                  <div class="link-url-row">
                    <div class="link-url-container">
                      <span class="share-url">{{ share.tokenPrefix }}...</span>
                    </div>
                  </div>
                  <div class="link-meta">
                    <span class="share-status">{{ statusText(share) }}</span>
                  </div>
                </div>
              </div>
            </div>

            <div class="share-footer">
              <p v-if="isExpired" class="share-expired-hint" data-testid="share-expired-hint">
                This entry has expired — extend expiry to create new share links.
              </p>
              <button
                class="create-new-link-btn"
                :disabled="isExpired"
                @click="currentView = 'create'"
              >
                + Create new link
              </button>
            </div>
          </template>
        </template>
      </template>

      <div v-else class="share-readonly-note" data-testid="share-readonly-note">
        {{ isPublic ? 'Public entry — anyone with the link can view.' : 'Quick copy links for this entry.' }}
      </div>

      <div class="quick-copy-section" data-testid="quick-copy-section">
        <div class="quick-copy-heading">Quick copy</div>
        <div
          v-for="item in quickCopyItems"
          :key="item.key"
          class="quick-copy-row"
          :data-testid="`quick-copy-row-${item.key}`"
        >
          <span class="quick-copy-label">{{ item.label }}</span>
          <div class="link-url-container" :title="item.value">
            <span class="share-url">{{ item.value }}</span>
          </div>
          <button
            type="button"
            class="quick-copy-btn"
            :class="{ copied: copiedQuickKey === item.key }"
            :aria-label="`Copy ${item.label}`"
            :data-testid="`quick-copy-btn-${item.key}`"
            @click="copyQuickItem(item.key, item.value)"
          >
            <CheckIcon v-if="copiedQuickKey === item.key" :size="14" class="copy-success" />
            <CopyIcon v-else :size="14" />
          </button>
        </div>
      </div>
    </div>

    <div v-if="canManageLinks && currentView === 'create'" class="create-view">
      <div class="share-header">
        <button class="back-btn" @click="currentView = 'list'">
          <ArrowLeftIcon :size="16" />
          Back
        </button>
        <span class="share-title">Create Link</span>
        <button class="share-close-btn" @click="emitClose" aria-label="Close">
          <XIcon :size="18" />
        </button>
      </div>

      <div class="create-form">
        <div class="form-label">
          <span>Expires in</span>
          <div class="pill-group expires-select" role="radiogroup" aria-label="Expires in">
            <button
              v-for="opt in expiryOptions"
              :key="opt.value"
              type="button"
              role="radio"
              class="pill-option"
              :class="{ active: expiresIn === opt.value }"
              :aria-checked="expiresIn === opt.value"
              :data-value="opt.value"
              @click="expiresIn = opt.value"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>

        <div class="form-label">
          <span>Max views</span>
          <div class="pill-group max-views-select" role="radiogroup" aria-label="Max views">
            <button
              v-for="opt in maxViewsOptions"
              :key="opt.value"
              type="button"
              role="radio"
              class="pill-option"
              :class="{ active: maxViewsOption === opt.value }"
              :aria-checked="maxViewsOption === opt.value"
              :data-value="opt.value"
              @click="maxViewsOption = opt.value"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>

        <div v-if="canPinVersion" class="form-label" data-testid="share-version-scope">
          <span>Version</span>
          <div class="pill-group version-scope-select" role="radiogroup" aria-label="Version scope">
            <button
              type="button"
              role="radio"
              class="pill-option"
              :class="{ active: pinMode === 'latest' }"
              :aria-checked="pinMode === 'latest'"
              data-testid="share-version-latest"
              @click="pinMode = 'latest'"
            >
              Always latest
            </button>
            <button
              type="button"
              role="radio"
              class="pill-option"
              :class="{ active: pinMode === 'pinned' }"
              :aria-checked="pinMode === 'pinned'"
              data-testid="share-version-pinned"
              @click="pinMode = 'pinned'"
            >
              Pin to v{{ currentVersion }}
            </button>
          </div>
        </div>

        <p v-if="isExpired" class="share-expired-hint" data-testid="share-expired-hint">
          This entry has expired — extend expiry to create new share links.
        </p>

        <p v-if="createError" class="create-error" data-testid="share-create-error">
          {{ createError }}
        </p>

        <button
          class="create-link-btn"
          :disabled="creating || isExpired"
          @click="createLink"
        >
          {{ creating ? 'Creating...' : 'Create link' }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useShareStore } from '@/stores/share'
import { useToast } from '@/composables/useToast'
import type { ShareInfo } from '@/types'
import {
  X as XIcon,
  Copy as CopyIcon,
  Check as CheckIcon,
  ChevronRight as ChevronRightIcon,
  ArrowLeft as ArrowLeftIcon,
} from 'lucide-vue-next'

const props = withDefaults(defineProps<{
  entrySlug: string
  canManageLinks?: boolean
  isPublic?: boolean
  isExpired?: boolean
  currentVersion?: number | null
  isHistorical?: boolean
}>(), {
  canManageLinks: true,
  isPublic: false,
  isExpired: false,
  currentVersion: null,
  isHistorical: false,
})

const emit = defineEmits<{
  created: []
  revoked: []
  close: []
}>()

const shareStore = useShareStore()
const toast = useToast()

const expiryOptions = [
  { value: '1h', label: '1h' },
  { value: '1d', label: '1d' },
  { value: '7d', label: '7d' },
  { value: '30d', label: '30d' },
  { value: 'never', label: 'Never' },
] as const

const maxViewsOptions = [
  { value: 'unlimited', label: 'Unlimited' },
  { value: '10', label: '10' },
  { value: '50', label: '50' },
  { value: '100', label: '100' },
] as const

type ViewMode = 'list' | 'create'
const currentView = ref<ViewMode>('list')
const expiresIn = ref('7d')
const canPinVersion = computed(() => typeof props.currentVersion === 'number' && props.currentVersion >= 1)
const pinMode = ref<'latest' | 'pinned'>(props.isHistorical ? 'pinned' : 'latest')
const maxViewsOption = ref('unlimited')
const creating = ref(false)
const createError = ref('')
const copiedId = ref<number | null>(null)
const copiedQuickKey = ref<string | null>(null)
const newlyCreatedId = ref<number | null>(null)
const expiredExpanded = ref(false)
let copyTimer: ReturnType<typeof setTimeout> | null = null
let quickCopyTimer: ReturnType<typeof setTimeout> | null = null

const quickCopyItems = computed(() => {
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  return [
    { key: 'link', label: 'Link', value: `${origin}/${props.entrySlug}` },
    { key: 'raw', label: 'Raw', value: `${origin}/${props.entrySlug}/raw` },
    { key: 'slug', label: 'Slug', value: props.entrySlug },
  ]
})

const activeShares = computed(() =>
  shareStore.shares.filter(s => s.revokedAt === null && !isShareExpired(s))
)

const expiredShares = computed(() =>
  shareStore.shares.filter(s => s.revokedAt !== null || isShareExpired(s))
)

function isShareExpired(share: ShareInfo): boolean {
  if (!share.expiresAt) return false
  return new Date(share.expiresAt) <= new Date()
}

function isMaxViewsReached(share: ShareInfo): boolean {
  return share.maxViews !== null && share.viewCount >= share.maxViews
}

function displayUrl(share: ShareInfo): string {
  const cached = shareStore.getShareUrl(share.id)
  if (cached) return cached
  return share.tokenPrefix + '...'
}

function statusText(share: ShareInfo): string {
  if (share.revokedAt !== null) return 'Revoked'
  if (isMaxViewsReached(share)) return 'View limit reached'
  const parts: string[] = []
  parts.push(`${share.viewCount}${share.maxViews ? '/' + share.maxViews : ''} views`)
  if (share.expiresAt) {
    const expires = new Date(share.expiresAt)
    const now = new Date()
    const diffMs = expires.getTime() - now.getTime()
    if (diffMs <= 0) return 'Expired'
    if (diffMs < 3600000) parts.push(`Expires in ${Math.floor(diffMs / 60000)}m`)
    else if (diffMs < 86400000) parts.push(`Expires in ${Math.floor(diffMs / 3600000)}h`)
    else parts.push(`Expires in ${Math.floor(diffMs / 86400000)}d`)
  } else {
    parts.push('Permanent')
  }
  return parts.join(' · ')
}

async function copyUrl(share: ShareInfo) {
  const url = displayUrl(share)
  try {
    await navigator.clipboard.writeText(url)
    copiedId.value = share.id
    if (copyTimer) clearTimeout(copyTimer)
    copyTimer = setTimeout(() => {
      copiedId.value = null
    }, 1500)
  } catch {
    toast.show('Failed to copy', 'error')
  }
}

async function copyQuickItem(key: string, value: string) {
  try {
    await navigator.clipboard.writeText(value)
    copiedQuickKey.value = key
    if (quickCopyTimer) clearTimeout(quickCopyTimer)
    quickCopyTimer = setTimeout(() => {
      copiedQuickKey.value = null
    }, 1500)
  } catch {
    toast.show('Failed to copy', 'error')
  }
}

async function revokeShare(id: number) {
  try {
    await shareStore.revokeShares(props.entrySlug, [id])
    toast.show('Link revoked', 'success')
    emit('revoked')
  } catch {
    toast.show('Failed to revoke link', 'error')
  }
}

function extractErrorMessage(err: unknown): string {
  const apiErr = err as {
    response?: { data?: { error?: { message?: string }; detail?: string } }
    message?: string
  } | null
  return (
    apiErr?.response?.data?.error?.message ||
    apiErr?.response?.data?.detail ||
    apiErr?.message ||
    'Failed to create link'
  )
}

async function createLink() {
  if (props.isExpired) return
  creating.value = true
  createError.value = ''
  try {
    const maxViews = maxViewsOption.value === 'unlimited' ? undefined : parseInt(maxViewsOption.value, 10)
    const expiresInPayload = expiresIn.value === 'never' ? '0' : expiresIn.value
    const pinnedVersion = canPinVersion.value && pinMode.value === 'pinned' ? props.currentVersion! : null
    const result = await shareStore.createShare(props.entrySlug, expiresInPayload, maxViews, pinnedVersion)
    newlyCreatedId.value = result.id
    currentView.value = 'list'
    emit('created')
    setTimeout(() => {
      newlyCreatedId.value = null
    }, 500)
  } catch (err) {
    const message = extractErrorMessage(err)
    createError.value = message
    toast.show(message, 'error')
  } finally {
    creating.value = false
  }
}

function emitClose() {
  emit('close')
}

onMounted(() => {
  if (props.canManageLinks) {
    shareStore.fetchShares(props.entrySlug)
  }
})

onBeforeUnmount(() => {
  if (copyTimer) clearTimeout(copyTimer)
  if (quickCopyTimer) clearTimeout(quickCopyTimer)
})
</script>

<style scoped>
.share-content {
  font-size: var(--font-sm);
}

.share-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px 8px;
  gap: 8px;
}

.share-title {
  font-size: var(--font-md);
  font-weight: 600;
  flex: 1;
}

.share-close-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--c-text-secondary);
  cursor: pointer;
  flex-shrink: 0;
}

.share-close-btn:hover {
  background: var(--c-surface-lower);
  color: var(--c-text);
}

.share-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 24px 16px;
  color: var(--c-text-secondary);
}

.loading-spinner {
  width: 16px;
  height: 16px;
  border: 2px solid var(--c-border);
  border-top-color: var(--c-accent);
  border-radius: 50%;
  animation: spin 0.6s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

.share-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 16px;
  color: var(--c-text-secondary);
}

.share-readonly-note {
  padding: 4px 16px 10px;
  font-size: 12px;
  color: var(--c-text-secondary);
}

.share-expired-hint {
  margin: 0;
  font-size: 11px;
  color: var(--c-warning, #d97706);
  text-align: center;
}

.create-error {
  margin: 0;
  font-size: 12px;
  color: var(--c-error);
  word-break: break-word;
}

.create-share-btn,
.create-link-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 8px 16px;
  background: var(--c-accent);
  color: var(--text-on-accent);
  border: none;
  border-radius: 6px;
  font-size: var(--font-sm);
  font-weight: 600;
  cursor: pointer;
  width: 100%;
}

.create-share-btn:hover,
.create-link-btn:hover {
  background: var(--c-accent-secondary);
}

.create-share-btn:disabled,
.create-link-btn:disabled,
.create-new-link-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.share-links {
  padding: 4px 0;
}

.share-link-row {
  padding: 8px 16px;
  border-left: 2px solid transparent;
}

.share-link-row.new-link {
  border-left-color: var(--c-success);
  animation: flash-border 0.5s ease-out;
}

@keyframes flash-border {
  0% { border-left-color: var(--c-success); }
  100% { border-left-color: var(--c-success); }
}

.share-link-row.expired {
  opacity: 0.6;
}

.link-url-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.link-url-container {
  flex: 1;
  min-width: 0;
  background: var(--c-surface-lower);
  border: 1px solid var(--c-border);
  border-radius: 4px;
  padding: 4px 8px;
  overflow: hidden;
}

.share-url {
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--c-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  display: block;
}

.copy-btn,
.quick-copy-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--c-text-tertiary);
  cursor: pointer;
  flex-shrink: 0;
}

.copy-btn:hover,
.quick-copy-btn:hover {
  color: var(--c-text);
  background: var(--c-surface-lower);
}

.copy-btn.copied,
.quick-copy-btn.copied {
  color: var(--c-success);
}

.copy-success {
  color: var(--c-success);
}

.link-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 4px;
}

.share-status {
  font-size: 11px;
  color: var(--c-text-tertiary);
}

.revoke-btn {
  font-size: 11px;
  color: var(--c-error);
  background: transparent;
  border: none;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 4px;
}

.revoke-btn:hover {
  background: var(--c-error-surface);
}

.expired-links-section {
  border-top: 1px solid var(--c-border);
  margin-top: 4px;
}

.expired-toggle {
  display: flex;
  align-items: center;
  gap: 4px;
  width: 100%;
  padding: 8px 16px;
  font-size: 12px;
  color: var(--c-text-tertiary);
  background: transparent;
  border: none;
  cursor: pointer;
}

.expired-toggle:hover {
  color: var(--c-text-secondary);
}

.expired-toggle svg {
  transition: transform 0.15s;
}

.expired-toggle svg.expanded {
  transform: rotate(90deg);
}

.expired-list {
  padding: 0 0 4px;
}

.share-footer {
  padding: 8px 16px;
  border-top: 1px solid var(--c-border);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.create-new-link-btn {
  background: transparent;
  border: none;
  color: var(--c-accent);
  font-size: var(--font-sm);
  cursor: pointer;
  padding: 4px 0;
  text-align: left;
}

.create-new-link-btn:hover {
  color: var(--c-accent-secondary);
}

.quick-copy-section {
  border-top: 1px solid var(--c-border);
  padding: 10px 16px 14px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.quick-copy-heading {
  font-size: 11px;
  font-weight: 600;
  color: var(--c-text-tertiary);
  text-transform: uppercase;
  letter-spacing: 0.04em;
  margin-bottom: 2px;
}

.quick-copy-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.quick-copy-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--c-text-secondary);
  width: 32px;
  flex-shrink: 0;
}

.create-view .share-header {
  gap: 4px;
}

.back-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: transparent;
  border: none;
  color: var(--c-text-secondary);
  font-size: var(--font-sm);
  cursor: pointer;
  padding: 4px 8px;
  border-radius: 4px;
}

.back-btn:hover {
  color: var(--c-text);
  background: var(--c-surface-lower);
}

.create-form {
  padding: 12px 16px 16px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.form-label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  color: var(--c-text-secondary);
  font-weight: 500;
}

.pill-group {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.pill-option {
  flex: 1 1 auto;
  min-width: 44px;
  padding: 6px 10px;
  border: 1px solid var(--c-border);
  border-radius: 6px;
  background: var(--c-surface-lower);
  color: var(--c-text-secondary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: all var(--transition-fast);
  text-align: center;
}

.pill-option:hover {
  border-color: var(--c-border-strong);
  color: var(--c-text);
}

.pill-option.active {
  background: var(--c-accent);
  border-color: var(--c-accent);
  color: var(--text-on-accent);
  font-weight: 600;
}
.share-pin-badge { display: inline-flex; align-items: center; padding: 1px 6px; margin-right: 6px; border-radius: 999px; font-size: 11px; font-weight: 600; background: var(--c-accent-subtle, rgba(59,130,246,0.12)); color: var(--c-accent, #2563eb); }
</style>
