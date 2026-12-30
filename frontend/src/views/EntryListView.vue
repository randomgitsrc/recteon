<!-- contract: G11-C5 -->
<template>
  <div ref="listContainerRef" class="entry-list">
    <header class="explore-header">
      <router-link to="/" class="explore-logo">
        <BrandSymbol :size="28" />
        <span class="explore-logo-word">Recteon</span>
      </router-link>
      <div class="explore-actions">
        <AuthButton v-if="authState === 'anonymous'" page-type="functional" @sign-in="showLogin = true" />
        <UserMenu v-else-if="authState === 'authenticated'" @logout="handleLogout" />
        <ThemeToggle />
      </div>
    </header>

    <div class="list-content">
      <EntryListToolbar
        v-model:origin-agent-input="originAgentInput"
        v-model:current-client-type="currentClientType"
        v-model:current-auth-type="currentAuthType"
        v-model:search-query="searchQuery"
        v-model:view-mode="viewMode"
        :owner="props.owner"
        :auth-state="authState"
        :is-banner-mode="isBannerMode"
        :show-tabs="showTabs"
        :show-chip="showChip"
        :tab-defs="tabDefs"
        :is-tab-active="isTabActive"
        :current-owner="currentOwner"
        :current-team="currentTeam"
        :current-team-info="currentTeamInfo"
        :current-tags="currentTags"
        :has-origin-filter="hasOriginFilter"
        :active-origin-filter-count="activeOriginFilterCount"
        :has-any-active-filter="hasAnyActiveFilter"
        :current-created-by-agent="currentCreatedByAgent"
        :current-credential-id="currentCredentialId"
        :origin-options="originOptions"
        :effective-sort="effectiveSort"
        :teams-chip-row-visible="teamsChipRowVisible"
        :team-chips="teamChips"
        :total="total"
        :loading="loading"
        @tablist-keydown="onTablistKeydown"
        @select-tab="selectTab"
        @clear-owner="clearOwnerFilter"
        @clear-team="clearTeamFilter"
        @remove-tag="removeTag"
        @clear-origin="clearOriginFilter"
        @apply-origin="applyOriginFilters"
        @reset-origin="handleResetOriginFilters"
        @reset-all="resetAllFilters"
        @select-team-chip="selectTeamChip"
        @search-keydown="onSearchKeydown"
        @clear-search="clearSearch"
        @update:sort="setSort"
        @open-filters="loadOriginOptions"
      />

      <div
        v-if="searchQuery"
        class="search-status sr-only"
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        <template v-if="loading">Searching...</template>
        <template v-else>{{ total }} result{{ total === 1 ? '' : 's' }}</template>
      </div>

      <div
        class="sr-only"
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        {{ authChangeAnnouncement }}
      </div>

      <div v-if="loading" class="loading-state" role="status" aria-live="polite">
        <div v-if="viewMode === 'grid'" class="entry-grid">
          <div v-for="i in 6" :key="i" class="skeleton-card">
            <div class="skeleton-bar skeleton-title"></div>
            <div class="skeleton-bar skeleton-meta"></div>
            <div class="skeleton-bar skeleton-tags"></div>
          </div>
        </div>
        <div v-else class="entry-panel">
          <div v-for="i in 6" :key="i" class="skeleton-row">
            <div class="skeleton-bar skeleton-title"></div>
            <div class="skeleton-bar skeleton-meta"></div>
          </div>
        </div>
      </div>

      <div v-else-if="ownerFound === false && props.owner" class="user-not-found">
        User <strong>@{{ props.owner }}</strong> not found
      </div>

      <div v-else-if="teamUnavailable" class="team-unavailable" data-testid="team-unavailable" role="status">
        <p class="team-unavailable-title">团队不可用</p>
        <p class="team-unavailable-desc">你无权访问该团队，或该团队不存在。</p>
        <button
          type="button"
          class="team-unavailable-clear"
          data-testid="team-unavailable-clear"
          @click="clearTeamFilter"
        >清除过滤</button>
      </div>

      <div v-else-if="error" class="error-state">
        <span>{{ error }}</span>
      </div>

      <div
        v-else-if="entries.length === 0"
        :data-testid="emptyTestId"
        class="team-state-empty"
      >
        <EmptyState
          icon="Search"
          :heading="emptyStateHeading"
          :description="emptyStateDescription"
        />
      </div>

      <template v-else>
        <div v-if="viewMode === 'grid'" class="entry-grid">
          <EntryCard
            v-for="entry in entries"
            :key="entry.id"
            :entry="entry"
            :is-owner="authStore.isOwner(entry.ownerId)"
            :current-username="currentUserUsername"
            :teams="allTeams"
            :teams-failed="teamsFailed"
            :variant="isMobile ? 'sheet' : 'icon'"
            :disabled="isVisibilityPending(entry.slug)"
            @change-visibility="handleVisibilityChange"
            @delete="confirmDeleteEntry"
          />
        </div>
        <div v-else class="entry-panel">
          <EntryListRow
            v-for="entry in entries"
            :key="entry.id"
            :entry="entry"
            :is-owner="authStore.isOwner(entry.ownerId)"
            :current-username="currentUserUsername"
            :teams="allTeams"
            :teams-failed="teamsFailed"
            :variant="isMobile ? 'sheet' : 'icon'"
            :disabled="isVisibilityPending(entry.slug)"
            @change-visibility="handleVisibilityChange"
            @delete="confirmDeleteEntry"
          />
        </div>

        <Pagination
          v-if="totalPages > 1"
          v-model:page="currentPage"
          :per-page="perPage"
          :total="total"
        />
      </template>
    </div>

    <EntryListFooter :app-version="appVersion" />

    <!-- Dialogs (teleported to body) -->
    <LoginDialog v-model:visible="showLogin" :allow-registration="true" />
    <ConfirmDialog
      v-model:visible="showConfirmDelete"
      title="Delete Entry"
      :message="deleteMessage"
      confirm-label="Delete"
      variant="destructive"
      @confirm="handleDelete"
      @cancel="cancelDelete"
    />
  </div>
</template>

<script setup lang="ts">
import BrandSymbol from '@/components/BrandSymbol.vue'
import { ref, computed, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { useRouter, onBeforeRouteUpdate } from 'vue-router'
import { storeToRefs } from 'pinia'
import { useEntryListStore } from '@/stores/entryList'
import { useAuthStore } from '@/stores/auth'
import { useTeamStore } from '@/stores/team'
import { useToast } from '@/composables/useToast'
import { useResponsiveLayout } from '@/composables/useResponsiveLayout'
import { useKeyboardScroll } from '@/composables/useKeyboardScroll'
import { loadViewMode, saveViewMode } from '@/composables/useViewMode'
import { useEntryListScroll } from '@/composables/useEntryListScroll'
import { useEntryListFilters } from '@/composables/useEntryListFilters'
import EntryListToolbar from '@/components/EntryListToolbar.vue'
import EntryListFooter from '@/components/EntryListFooter.vue'
import EntryListRow from '@/components/EntryListRow.vue'
import EntryCard from '@/components/EntryCard.vue'
import EmptyState from '@/components/EmptyState.vue'
import AuthButton from '@/components/AuthButton.vue'
import UserMenu from '@/components/UserMenu.vue'
import ThemeToggle from '@/components/ThemeToggle.vue'
import Pagination from '@/components/Pagination.vue'
import LoginDialog from '@/components/LoginDialog.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import type { Entry } from '@/types'
import type { VisibilityTarget } from '@/utils/visibility-options'

declare const __APP_VERSION__: string
const appVersion = ref(__APP_VERSION__)

const props = defineProps<{
  owner?: string
}>()

const entryStore = useEntryListStore()
const authStore = useAuthStore()
const teamStore = useTeamStore()
const toast = useToast()
const router = useRouter()
const { entries, loading, error, total, perPage, ownerFound } = storeToRefs(entryStore)
const { loadEntries } = entryStore
const {
  owned: rawOwned,
  joined: rawJoined,
  teamsLoaded: rawTeamsLoaded,
  error: rawTeamsError,
} = storeToRefs(teamStore)
const { loadMyTeams, isMemberOf: isTeamMember } = teamStore
const { user, authState } = storeToRefs(authStore)

// storeToRefs 在部分旧测试里被 mock 成空对象（无 team store 键）→ 容错访问
const myOwned = computed(() => rawOwned?.value ?? [])
const myJoined = computed(() => rawJoined?.value ?? [])
const teamsLoaded = computed(() => rawTeamsLoaded?.value ?? false)
const allTeams = computed(() => [...myOwned.value, ...myJoined.value])
const teamsFailed = computed(() => (rawTeamsError?.value ?? null) !== null)

const { isMobile, handleResize } = useResponsiveLayout()
const listContainerRef = ref<HTMLElement | null>(null)
useKeyboardScroll(listContainerRef, { fallbackToWindow: true })

const { handleWindowScroll, initScrollRestore, persistScrollOnUnmount } = useEntryListScroll({
  listContainerRef,
  getOwner: () => props.owner,
  loading,
  entryCount: computed(() => entries.value.length),
})

function ensureMyTeamsLoaded() {
  if (authState.value === 'authenticated' && !teamsLoaded.value) {
    loadMyTeams()
  }
}

const {
  tabDefs,
  currentOwner,
  currentStatus,
  currentStarred,
  currentTags,
  currentTeam,
  currentCreatedByAgent,
  originAgentInput,
  currentClientType,
  currentAuthType,
  currentCredentialId,
  effectiveSort,
  activeView,
  unavailableTeam,
  searchQuery,
  currentPage,
  originOptions,
  hasOriginFilter,
  activeOriginFilterCount,
  hasAnyActiveFilter,
  effectiveOwner,
  effectiveStatus,
  isTabActive,
  loadOriginOptions,
  loadCurrent,
  clearSearch,
  onSearchKeydown,
  setSort,
  applyOriginFilters,
  clearOriginFilter,
  selectTab,
  selectTeamChip,
  clearTeamFilter,
  clearOwnerFilter,
  removeTag,
  resetAllFilters,
  onTablistKeydown,
  resetOriginFilters,
  applyUrlToState,
  isRouteUpdateSuppressed,
} = useEntryListFilters({
  router,
  getOwner: () => props.owner,
  authState,
  perPage,
  teamsLoaded,
  isTeamMember,
  ensureMyTeamsLoaded,
  loadEntries,
})

function handleResetOriginFilters() {
  resetOriginFilters()
  applyOriginFilters()
}

function isVisibilityPending(slug: string): boolean {
  const inFlight: Set<string> | undefined = entryStore.inFlight
  return inFlight ? inFlight.has(slug) : false
}

const authChangeAnnouncement = ref('')
const isBannerMode = computed(() => !!(props.owner) && props.owner !== 'me' && ownerFound.value !== false)
const showTabs = computed(() => authState.value === 'authenticated' && !isBannerMode.value)
const showChip = computed(() => !!currentOwner.value && currentOwner.value !== 'me' && !props.owner)
const currentUserUsername = computed(() => user.value?.username ?? null)

const teamChips = computed(() => {
  if (activeView.value !== 'teams') return []
  return allTeams.value
})
const teamsChipRowVisible = computed(() => showTabs.value && activeView.value === 'teams' && !props.owner)
const currentTeamInfo = computed(() => allTeams.value.find((t) => t.slug === currentTeam.value) ?? null)
const teamUnavailable = computed(() => authState.value === 'authenticated' && !!unavailableTeam.value)

const teamEmptyVisible = computed(() =>
  authState.value === 'authenticated'
  && !!currentTeam.value
  && !teamUnavailable.value
  && !loading.value
  && !error.value
  && entries.value.length === 0,
)

const teamsEmptyVisible = computed(() =>
  authState.value === 'authenticated'
  && activeView.value === 'teams'
  && !currentTeam.value
  && !loading.value
  && !error.value
  && myOwned.value.length === 0
  && myJoined.value.length === 0
  && entries.value.length === 0,
)

const emptyTestId = computed(() => {
  if (teamEmptyVisible.value) return 'team-empty'
  if (teamsEmptyVisible.value) return 'teams-empty'
  return undefined
})

const emptyStateHeading = computed(() => {
  if (ownerFound.value === true && props.owner) return `No entries from @${props.owner}`
  if (teamEmptyVisible.value) return '该团队暂无内容'
  if (teamsEmptyVisible.value) return '暂无团队内容'
  if (currentStarred.value) return '暂无星标内容'
  if (currentStatus.value === 'archived') return '暂无已归档条目'
  return 'No entries found'
})

const emptyStateDescription = computed(() => {
  if (teamEmptyVisible.value) return '该团队还没有发布任何内容。'
  if (teamsEmptyVisible.value) return '你可以创建或加入团队，也可以从下方管理你的团队。'
  return ''
})

const viewMode = ref<'grid' | 'list'>(loadViewMode())
const showLogin = ref(false)
const showConfirmDelete = ref(false)
const deleteTarget = ref<Entry | null>(null)
const deleteMessage = computed(() =>
  deleteTarget.value ? `Are you sure you want to delete "${deleteTarget.value.summary}"?` : '',
)
const totalPages = computed(() => Math.ceil(total.value / perPage.value))

function handleLogout() {
  if (currentStatus.value === 'archived') currentStatus.value = null
  currentTeam.value = null
  activeView.value = 'all'
  authStore.logout()
  toast.show('Logged out', 'success')
}

function confirmDeleteEntry(entry: Entry) {
  deleteTarget.value = entry
  showConfirmDelete.value = true
}

async function handleDelete() {
  if (!deleteTarget.value) return
  const success = await entryStore.deleteEntry(deleteTarget.value.slug)
  toast.show(success ? 'Entry deleted' : 'Failed to delete entry', success ? 'success' : 'error')
  deleteTarget.value = null
}

function cancelDelete() {
  deleteTarget.value = null
}

async function handleVisibilityChange(payload: { entry: Entry; target: VisibilityTarget }) {
  const { entry, target } = payload
  const result = await entryStore.setVisibility(entry, target)
  if (!result.ok) {
    toast.show('Failed to change visibility', 'error')
    return
  }
  if (target.kind === 'teams') {
    toast.show(`Shared with ${target.teamNames.join('、')}`, 'success')
  } else if (target.kind === 'team') {
    toast.show(`Shared with Team ${target.teamName}`, 'success')
  } else if (target.kind === 'public') {
    toast.show('Made public', 'success')
  } else {
    toast.show('Now private', 'success')
  }
  if (result.revokedShares > 0) {
    toast.show(`${result.revokedShares} share link(s) revoked — entry is now public`, 'warning')
  }
}

watch(viewMode, (mode) => {
  saveViewMode(mode)
})

watch(
  () => props.owner,
  (newOwner) => {
    if (newOwner) {
      currentOwner.value = null
      currentStatus.value = null
      currentStarred.value = false
      currentTeam.value = null
      activeView.value = 'all'
      currentPage.value = 1
      loadEntries({
        page: 1,
        perPage: perPage.value,
        owner: newOwner,
        starred: undefined,
        q: searchQuery.value || undefined,
        tags: currentTags.value.length ? currentTags.value : undefined,
      })
    }
  },
)

// 初始恢复在 setup 期同步执行（首帧即生效，URL team/view 决定不可用态/空态）
applyUrlToState()
if (authState.value === 'authenticated') ensureMyTeamsLoaded()

watch(authState, (newState, oldState) => {
  if (newState === 'authenticated' && oldState !== 'authenticated') {
    authChangeAnnouncement.value = 'Signed in. List refreshed.'
    applyUrlToState()
    ensureMyTeamsLoaded()
    loadOriginOptions()
    if (!teamUnavailable.value) {
      currentPage.value = 1
      loadCurrent(1)
    }
  } else if (newState === 'anonymous' && oldState === 'authenticated') {
    authChangeAnnouncement.value = 'Signed out. List refreshed.'
    const wasFiltered =
      currentStarred.value
      || currentStatus.value === 'archived'
      || currentTeam.value
      || hasOriginFilter.value
    currentStarred.value = false
    currentStatus.value = null
    currentTeam.value = null
    resetOriginFilters()
    activeView.value = 'all'
    unavailableTeam.value = null
    if (wasFiltered) {
      nextTick(() => {
        document.querySelector<HTMLButtonElement>('.owner-tab[data-testid="tab-all"]')?.focus()
      })
    }
    currentPage.value = 1
    loadEntries(
      {
        page: 1,
        perPage: perPage.value,
        owner: effectiveOwner.value,
        status: effectiveStatus.value,
        starred: undefined,
        team: undefined,
        q: searchQuery.value || undefined,
        tags: currentTags.value.length ? currentTags.value : undefined,
      },
      { clearOnError: false },
    )
  }
})

onMounted(() => {
  window.addEventListener('resize', handleResize)
  window.addEventListener('scroll', handleWindowScroll, { passive: true })
  if (props.owner) {
    currentOwner.value = null
  }
  if (!teamUnavailable.value) {
    loadCurrent(currentPage.value)
  }
  if (authState.value === 'authenticated') {
    loadOriginOptions()
  }
  initScrollRestore()
})

onBeforeUnmount(() => {
  persistScrollOnUnmount()
  window.removeEventListener('resize', handleResize)
  window.removeEventListener('scroll', handleWindowScroll)
})

onBeforeRouteUpdate((to) => {
  if (isRouteUpdateSuppressed()) return
  if (to.path !== '/explore' && !to.path.startsWith('/users/')) return

  window.history.replaceState({}, '', to.fullPath)
  applyUrlToState()
  if (!teamUnavailable.value) {
    loadCurrent(currentPage.value)
  }
})
</script>

<style scoped>
.entry-list { min-height: 100vh; background: var(--c-bg); display: flex; flex-direction: column; }

.explore-header {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  background: var(--c-surface);
  border-bottom: 1px solid var(--c-border);
  padding: 0 var(--space-5);
  height: var(--header-height);
  flex-shrink: 0;
}

.explore-logo {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  text-decoration: none;
  flex-shrink: 0;
}

.explore-logo-word {
  font-size: 20px;
  font-weight: 600;
  color: var(--c-text);
  letter-spacing: -0.02em;
}

.explore-logo:hover .explore-logo-word {
  color: var(--c-accent);
}

.explore-actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-shrink: 0;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border-width: 0;
}

.list-content { padding: var(--space-4); max-width: 1200px; margin: 0 auto; width: 100%; flex: 1; }

.loading-state {
  text-align: center;
  padding: 0;
  color: var(--c-text-secondary);
}

.skeleton-card {
  background: var(--c-surface);
  border: 1px solid var(--c-border-strong);
  border-radius: 14px;
  padding: var(--space-4);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.skeleton-row {
  padding: var(--space-4) var(--space-5);
  border-bottom: 1px solid var(--c-border);
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.skeleton-bar {
  border-radius: 6px;
  background: var(--c-border);
  animation: shimmer 1.5s infinite;
}

.skeleton-title { height: 16px; width: 70%; }
.skeleton-meta { height: 13px; width: 45%; }
.skeleton-tags { height: 22px; width: 55%; }

@keyframes shimmer {
  0% { opacity: 1; }
  50% { opacity: 0.5; }
  100% { opacity: 1; }
}

.error-state {
  text-align: center;
  padding: var(--space-7);
  color: var(--c-error);
}

.user-not-found {
  text-align: center;
  padding: var(--space-7);
  color: var(--c-text-secondary);
  font-size: var(--font-md);
}

.team-unavailable {
  text-align: center;
  padding: var(--space-7) var(--space-4);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-3);
}

.team-unavailable-title {
  font-size: var(--font-lg);
  font-weight: 600;
  color: var(--c-text);
  margin: 0;
}

.team-unavailable-desc {
  font-size: var(--font-sm);
  color: var(--c-text-secondary);
  margin: 0;
}

.team-unavailable-clear {
  padding: var(--space-2) var(--space-4);
  border-radius: var(--radius-md);
  border: 1px solid var(--c-border-strong);
  background: var(--c-surface);
  color: var(--c-text);
  font-size: var(--font-sm);
  font-weight: 500;
  cursor: pointer;
  min-height: 44px;
  display: inline-flex;
  align-items: center;
  transition: all var(--transition-fast);
}

.team-unavailable-clear:hover {
  background: var(--c-surface-lower);
}

.team-state-empty {
  min-height: 200px;
}

.entry-panel {
  background: var(--c-surface);
  border: 1px solid var(--c-border-strong);
  border-radius: 14px;
}

.entry-panel > .entry-list-row:first-child {
  border-top-left-radius: 13px;
  border-top-right-radius: 13px;
}

.entry-panel > .entry-list-row:last-child {
  border-bottom-left-radius: 13px;
  border-bottom-right-radius: 13px;
}

.entry-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: var(--space-4);
}
</style>
