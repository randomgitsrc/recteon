<!-- contract: G11-C5 -->
<template>
  <div class="explore-toolbar-shell">
    <!-- Row 1: Scope Tabs / Owner Banner + Primary Publish CTA -->
    <div v-if="isBannerMode || showTabs" class="toolbar-scope-row">
      <BannerBar v-if="isBannerMode" :username="owner!" />

      <div
        v-if="showTabs"
        class="owner-tabs"
        role="tablist"
        aria-label="内容过滤"
        @keydown="emit('tablist-keydown', $event)"
      >
        <button
          v-for="tab in tabDefs"
          :key="tab.key"
          type="button"
          role="tab"
          class="owner-tab"
          :data-testid="tab.testid"
          :class="{ active: isTabActive(tab.key) }"
          :aria-selected="isTabActive(tab.key) ? 'true' : 'false'"
          @click="emit('select-tab', tab.key)"
        >{{ tab.label }}</button>
      </div>

      <router-link
        v-if="authState === 'authenticated' && !owner"
        class="explore-publish-button"
        data-testid="explore-publish-button"
        to="/publish"
      >Publish</router-link>
    </div>

    <!-- Row 2: Spacious Search + Filters Toggle + Sort + View Toggle -->
    <div class="content-toolbar">
      <div class="explore-search">
        <SearchInput
          :model-value="searchQuery"
          placeholder="Search summaries, tags, files, slugs & content..."
          @update:model-value="emit('update:searchQuery', $event)"
          @keydown="emit('search-keydown', $event)"
          @clear="emit('clear-search')"
        />
      </div>

      <div class="toolbar-controls">
        <button
          v-if="showOriginFilters"
          type="button"
          class="filters-toggle-btn"
          :class="{ active: filterPanelOpen || hasOriginFilter }"
          data-testid="filters-toggle-btn"
          :aria-expanded="filterPanelOpen ? 'true' : 'false'"
          @click="toggleFilterPanel"
        >
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/></svg>
          <span>Filters</span>
          <span
            v-if="activeOriginFilterCount > 0"
            class="filters-badge"
            data-testid="filters-active-badge"
          >{{ activeOriginFilterCount }}</span>
        </button>

        <select
          :value="effectiveSort"
          class="sort-select"
          data-testid="explore-sort-select"
          aria-label="Sort entries"
          @change="onSortChange"
        >
          <option v-if="hasSearchQuery" value="relevance">Sort: Relevance</option>
          <option value="newest">Sort: Newest</option>
          <option value="oldest">Sort: Oldest</option>
        </select>

        <div class="view-toggle" role="group" aria-label="View mode">
          <button
            type="button"
            class="view-toggle-btn"
            :class="{ active: viewMode === 'grid' }"
            title="Grid view"
            aria-label="Grid view"
            @click="emit('update:viewMode', 'grid')"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/></svg>
          </button>
          <button
            type="button"
            class="view-toggle-btn"
            :class="{ active: viewMode === 'list' }"
            title="List view"
            aria-label="List view"
            @click="emit('update:viewMode', 'list')"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>
          </button>
        </div>

        <router-link
          v-if="authState === 'authenticated' && !owner && !showTabs && !isBannerMode"
          class="explore-publish-button"
          data-testid="explore-publish-button"
          to="/publish"
        >Publish</router-link>
      </div>
    </div>

    <!-- Collapsible On-Demand Origin Filter Panel -->
    <ExploreFilterPanel
      v-if="showOriginFilters && filterPanelOpen"
      :origin-options="originOptions"
      :origin-agent-input="originAgentInput"
      :current-client-type="currentClientType"
      :current-auth-type="currentAuthType"
      :has-origin-filter="hasOriginFilter"
      @update:origin-agent-input="emit('update:originAgentInput', $event)"
      @update:current-client-type="emit('update:currentClientType', $event)"
      @update:current-auth-type="emit('update:currentAuthType', $event)"
      @apply-origin="emit('apply-origin')"
      @reset-origin="emit('reset-origin')"
    />

    <!-- Teams Chip Row -->
    <div v-if="teamsChipRowVisible" class="teams-chip-row">
      <button
        v-for="team in teamChips"
        :key="team.slug"
        type="button"
        class="team-chip"
        :data-testid="`teams-chip-${team.slug}`"
        :class="{ active: currentTeam === team.slug }"
        @click="emit('select-team-chip', team.slug)"
      >{{ team.name }}</button>
      <router-link class="teams-manage-link" data-testid="teams-manage-link" to="/teams">管理团队</router-link>
    </div>

    <!-- Active Filter Chips + Accurate Total Result Count -->
    <div
      v-if="hasSecondaryMetaRow"
      class="toolbar-meta-row"
    >
      <div class="filter-chip-bar">
        <FilterChip v-if="showChip" :label="`@${currentOwner}`" @dismiss="emit('clear-owner')" />
        <FilterChip
          v-if="currentTeam && currentTeamInfo"
          :label="currentTeamInfo.name"
          :dismiss-label="`移除团队过滤：${currentTeamInfo.name}`"
          :data-testid="`team-chip-${currentTeam}`"
          @dismiss="emit('clear-team')"
        />
        <FilterChip
          v-for="tag in currentTags"
          :key="tag"
          :label="`#${tag}`"
          @dismiss="emit('remove-tag', tag)"
        />
        <FilterChip
          v-if="currentCreatedByAgent"
          :label="`agent:${currentCreatedByAgent}`"
          data-testid="origin-chip-agent"
          @dismiss="emit('clear-origin', 'created_by_agent')"
        />
        <FilterChip
          v-if="currentClientType"
          :label="clientChipLabel"
          data-testid="origin-chip-client"
          @dismiss="emit('clear-origin', 'client_type')"
        />
        <FilterChip
          v-if="currentAuthType"
          :label="`auth:${currentAuthType}`"
          data-testid="origin-chip-auth"
          @dismiss="emit('clear-origin', 'auth_type')"
        />
        <FilterChip
          v-if="currentCredentialId"
          :label="`cred:${currentCredentialId}`"
          data-testid="origin-chip-credential"
          @dismiss="emit('clear-origin', 'created_by_credential_id')"
        />
        <button
          v-if="hasAnyActiveFilter"
          type="button"
          class="reset-all-btn"
          data-testid="explore-reset-filters"
          @click="emit('reset-all')"
        >Reset</button>
      </div>

      <div
        v-if="!loading"
        class="result-count"
        data-testid="explore-result-count"
      >
        {{ total }} {{ total === 1 ? 'result' : 'results' }}
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import BannerBar from '@/components/BannerBar.vue'
import ExploreFilterPanel from '@/components/ExploreFilterPanel.vue'
import FilterChip from '@/components/FilterChip.vue'
import SearchInput from '@/components/SearchInput.vue'
import type { OriginFilterKey, TabDef, TabKey } from '@/composables/useEntryListFilters'
import type { AuthState, EntrySortOrder, OriginFilterOptions, Team } from '@/types'

const props = defineProps<{
  owner?: string
  authState: AuthState
  isBannerMode: boolean
  showTabs: boolean
  showChip: boolean
  tabDefs: TabDef[]
  isTabActive: (key: TabKey) => boolean
  currentOwner: string | null
  currentTeam: string | null
  currentTeamInfo: Team | null
  currentTags: string[]
  hasOriginFilter: boolean
  activeOriginFilterCount: number
  hasAnyActiveFilter: boolean
  currentCreatedByAgent: string | null
  originAgentInput: string
  currentClientType: string
  currentAuthType: string
  currentCredentialId: string | null
  originOptions: OriginFilterOptions
  effectiveSort: EntrySortOrder
  teamsChipRowVisible: boolean
  teamChips: Team[]
  searchQuery: string
  viewMode: 'grid' | 'list'
  total: number
  loading: boolean
}>()

const emit = defineEmits<{
  'tablist-keydown': [event: KeyboardEvent]
  'select-tab': [key: TabKey]
  'clear-owner': []
  'clear-team': []
  'remove-tag': [tag: string]
  'clear-origin': [key: OriginFilterKey]
  'apply-origin': []
  'reset-origin': []
  'reset-all': []
  'update:originAgentInput': [value: string]
  'update:currentClientType': [value: string]
  'update:currentAuthType': [value: string]
  'select-team-chip': [slug: string]
  'update:searchQuery': [value: string]
  'search-keydown': [event: KeyboardEvent]
  'clear-search': []
  'update:sort': [order: EntrySortOrder]
  'update:viewMode': [mode: 'grid' | 'list']
  'open-filters': []
}>()

const filterPanelOpen = ref(props.hasOriginFilter)

watch(
  () => props.hasOriginFilter,
  (active) => {
    if (active) filterPanelOpen.value = true
  },
)

const showOriginFilters = computed(() => props.authState === 'authenticated' && !props.isBannerMode)
const hasSearchQuery = computed(() => props.searchQuery.trim().length > 0)

const clientChipLabel = computed(() =>
  props.currentClientType === '__unknown__'
    ? 'client:unknown'
    : `client:${props.currentClientType}`,
)

const hasSecondaryMetaRow = computed(() =>
  props.showChip
  || props.currentTags.length > 0
  || !!(props.currentTeam && props.currentTeamInfo)
  || props.hasOriginFilter
  || props.hasAnyActiveFilter
  || hasSearchQuery.value
  || props.total > 0,
)

function toggleFilterPanel() {
  filterPanelOpen.value = !filterPanelOpen.value
  if (filterPanelOpen.value) {
    emit('open-filters')
  }
}

function onSortChange(event: Event) {
  const val = (event.target as HTMLSelectElement).value as EntrySortOrder
  emit('update:sort', val)
}
</script>

<style scoped>
.explore-toolbar-shell {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  margin-bottom: var(--space-4);
}

.toolbar-scope-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  border-bottom: 1px solid var(--c-border);
}

.owner-tabs {
  display: flex;
  gap: var(--space-1);
  overflow-x: auto;
  scrollbar-width: none;
  -webkit-overflow-scrolling: touch;
  min-width: 0;
  flex: 1 1 auto;
}

.owner-tabs::-webkit-scrollbar {
  display: none;
}

.owner-tab {
  padding: var(--space-1) var(--space-3);
  border: none;
  background: none;
  color: var(--c-text-secondary);
  cursor: pointer;
  font-size: var(--font-sm);
  font-weight: 500;
  border-bottom: 2px solid transparent;
  margin-bottom: -1px;
  transition: all var(--transition-fast);
  min-height: 44px;
  display: inline-flex;
  align-items: center;
  white-space: nowrap;
  flex-shrink: 0;
}

.owner-tab:hover { color: var(--c-text); }
.owner-tab.active { color: var(--c-accent); border-bottom-color: var(--c-accent); }

.content-toolbar {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.explore-search {
  flex: 1 1 280px;
  min-width: 220px;
}

.toolbar-controls {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-shrink: 0;
  flex-wrap: wrap;
}

.filters-toggle-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 12px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface);
  color: var(--c-text-secondary);
  font-size: var(--font-sm);
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  transition: all var(--transition-fast);
}

.filters-toggle-btn:hover {
  border-color: var(--c-accent);
  color: var(--c-text);
}

.filters-toggle-btn.active {
  border-color: var(--c-accent);
  background: var(--c-accent-surface);
  color: var(--c-accent);
}

.filters-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--c-accent);
  color: var(--text-on-accent);
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
}

.sort-select {
  height: 36px;
  padding: 0 var(--space-2);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface);
  color: var(--c-text);
  font-size: var(--font-sm);
  cursor: pointer;
  transition: border-color var(--transition-fast);
}

.sort-select:focus {
  outline: none;
  border-color: var(--c-accent);
}

.explore-publish-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 36px;
  padding: 0 16px;
  border-radius: var(--radius-lg);
  background: var(--c-accent);
  color: var(--text-on-accent);
  border: 1px solid var(--c-accent);
  box-shadow: 0 4px 14px var(--c-glow);
  font-size: var(--font-sm);
  font-weight: 600;
  text-decoration: none;
  white-space: nowrap;
  flex-shrink: 0;
  margin-bottom: 4px;
  transition: all var(--transition-fast);
}

.explore-publish-button:hover {
  background: var(--c-accent-secondary);
  border-color: var(--c-accent-secondary);
}

.explore-publish-button:focus-visible {
  outline: 2px solid var(--c-accent-secondary);
  outline-offset: 2px;
}

.view-toggle {
  display: inline-flex;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--c-surface);
}

.view-toggle-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border: none;
  background: transparent;
  color: var(--c-text-tertiary);
  cursor: pointer;
  padding: 0;
  transition: all var(--transition-fast);
}

.view-toggle-btn:hover {
  background: var(--c-surface-lower);
  color: var(--c-text);
}

.view-toggle-btn.active {
  background: var(--c-accent-surface);
  color: var(--c-accent);
}

.teams-chip-row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.team-chip {
  display: inline-flex;
  align-items: center;
  padding: var(--space-1) var(--space-3);
  border-radius: var(--radius-full, 999px);
  border: 1px solid var(--c-border);
  background: var(--c-surface);
  color: var(--c-text-secondary);
  font-size: var(--font-sm);
  cursor: pointer;
  transition: all var(--transition-fast);
}

.team-chip:hover {
  border-color: var(--c-accent);
  color: var(--c-text);
}

.team-chip.active {
  background: var(--c-accent-surface);
  border-color: var(--c-accent);
  color: var(--c-accent);
}

.teams-manage-link {
  display: inline-flex;
  align-items: center;
  padding: var(--space-1) var(--space-3);
  border-radius: var(--radius-md);
  border: none;
  background: none;
  color: var(--c-accent);
  font-size: var(--font-sm);
  font-weight: 500;
  text-decoration: none;
  cursor: pointer;
  transition: all var(--transition-fast);
}

.teams-manage-link:hover {
  background: var(--c-accent-surface);
}

.toolbar-meta-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  flex-wrap: wrap;
  min-height: 24px;
}

.filter-chip-bar {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.reset-all-btn {
  border: none;
  background: transparent;
  color: var(--c-accent);
  font-size: var(--font-xs);
  font-weight: 500;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: var(--radius-sm, 6px);
  transition: background var(--transition-fast);
}

.reset-all-btn:hover {
  background: var(--c-accent-surface);
}

.result-count {
  margin-left: auto;
  font-size: var(--font-xs);
  color: var(--c-text-tertiary);
  white-space: nowrap;
}

@media (max-width: 768px) {
  .toolbar-scope-row {
    gap: var(--space-2);
  }
  .explore-search {
    flex: 1 1 100%;
    min-width: 0;
  }
  .toolbar-controls {
    width: 100%;
    justify-content: space-between;
  }
  .sort-select {
    flex: 1 1 auto;
  }
}

@media (max-width: 480px) {
  .explore-publish-button {
    padding: 0 12px;
    font-size: var(--font-xs);
  }
}
</style>
