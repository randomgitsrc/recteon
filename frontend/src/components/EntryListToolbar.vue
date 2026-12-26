<!-- contract: G11-C5 -->
<template>
  <div class="content-toolbar">
    <div class="toolbar-left">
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

      <div
        v-if="showChip || currentTags.length || (currentTeam && currentTeamInfo) || hasOriginFilter"
        class="filter-chip-bar"
      >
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
          :label="tag"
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
          :label="`client:${currentClientType}`"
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
      </div>

      <div
        v-if="authState === 'authenticated' && !isBannerMode"
        class="origin-filter-bar"
        data-testid="origin-filter-bar"
      >
        <input
          :value="originAgentInput"
          class="origin-filter-input"
          data-testid="origin-filter-agent"
          type="text"
          placeholder="Agent key..."
          aria-label="Filter by agent key"
          @input="emit('update:originAgentInput', ($event.target as HTMLInputElement).value)"
          @keydown.enter="emit('apply-origin')"
          @blur="emit('apply-origin')"
        />
        <select
          :value="currentClientType"
          class="origin-filter-select"
          data-testid="origin-filter-client"
          aria-label="Filter by client type"
          @change="onClientTypeChange"
        >
          <option value="">All clients</option>
          <option value="gemini">Gemini</option>
          <option value="claude">Claude</option>
          <option value="chatgpt">ChatGPT</option>
          <option value="cli">CLI</option>
          <option value="web">Web</option>
          <option value="mcp">MCP</option>
          <option value="other">Other</option>
        </select>
        <select
          :value="currentAuthType"
          class="origin-filter-select"
          data-testid="origin-filter-auth"
          aria-label="Filter by auth type"
          @change="onAuthTypeChange"
        >
          <option value="">All auth</option>
          <option value="oauth">OAuth</option>
          <option value="api_key">API Key</option>
          <option value="session">Session</option>
        </select>
      </div>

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
    </div>

    <div class="toolbar-right">
      <router-link
        v-if="authState === 'authenticated' && !owner"
        class="explore-publish-button"
        data-testid="explore-publish-button"
        to="/publish"
      >Publish</router-link>
      <div class="explore-search">
        <SearchInput
          :model-value="searchQuery"
          placeholder="Search titles, tags & content..."
          @update:model-value="emit('update:searchQuery', $event)"
          @keydown="emit('search-keydown', $event)"
          @clear="emit('clear-search')"
        />
      </div>
      <div class="view-toggle">
        <button
          class="view-toggle-btn"
          :class="{ active: viewMode === 'grid' }"
          title="Grid view"
          @click="emit('update:viewMode', 'grid')"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/></svg>
        </button>
        <button
          class="view-toggle-btn"
          :class="{ active: viewMode === 'list' }"
          title="List view"
          @click="emit('update:viewMode', 'list')"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import BannerBar from '@/components/BannerBar.vue'
import FilterChip from '@/components/FilterChip.vue'
import SearchInput from '@/components/SearchInput.vue'
import type { OriginFilterKey, TabDef, TabKey } from '@/composables/useEntryListFilters'
import type { AuthState, Team } from '@/types'

defineProps<{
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
  currentCreatedByAgent: string | null
  originAgentInput: string
  currentClientType: string
  currentAuthType: string
  currentCredentialId: string | null
  teamsChipRowVisible: boolean
  teamChips: Team[]
  searchQuery: string
  viewMode: 'grid' | 'list'
}>()

const emit = defineEmits<{
  'tablist-keydown': [event: KeyboardEvent]
  'select-tab': [key: TabKey]
  'clear-owner': []
  'clear-team': []
  'remove-tag': [tag: string]
  'clear-origin': [key: OriginFilterKey]
  'apply-origin': []
  'update:originAgentInput': [value: string]
  'update:currentClientType': [value: string]
  'update:currentAuthType': [value: string]
  'select-team-chip': [slug: string]
  'update:searchQuery': [value: string]
  'search-keydown': [event: KeyboardEvent]
  'clear-search': []
  'update:viewMode': [mode: 'grid' | 'list']
}>()

function onClientTypeChange(event: Event) {
  emit('update:currentClientType', (event.target as HTMLSelectElement).value)
  emit('apply-origin')
}

function onAuthTypeChange(event: Event) {
  emit('update:currentAuthType', (event.target as HTMLSelectElement).value)
  emit('apply-origin')
}
</script>

<style scoped>
.explore-search {
  max-width: 280px;
  min-width: 0;
}

.owner-tabs {
  display: flex;
  gap: var(--space-1);
  border-bottom: 1px solid var(--c-border);
  padding-bottom: var(--space-1);
  overflow-x: auto;
  scrollbar-width: none;
  -webkit-overflow-scrolling: touch;
}

.owner-tabs::-webkit-scrollbar {
  display: none;
}

.filter-chip-bar {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.origin-filter-bar {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.origin-filter-input,
.origin-filter-select {
  height: 30px;
  padding: 0 var(--space-2);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface);
  color: var(--c-text);
  font-size: var(--font-xs);
}

.origin-filter-input {
  width: 120px;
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
  justify-content: space-between;
  gap: var(--space-3);
  margin-bottom: var(--space-4);
}

.toolbar-left {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.toolbar-right {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-shrink: 0;
}

.explore-publish-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 40px;
  padding: 0 18px;
  border-radius: var(--radius-lg);
  background: var(--c-accent);
  color: var(--text-on-accent);
  border: 1px solid var(--c-accent);
  box-shadow: 0 6px 20px var(--c-glow);
  font-size: var(--font-sm);
  font-weight: 600;
  text-decoration: none;
  white-space: nowrap;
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
}

.view-toggle-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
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

@media (max-width: 640px) {
  .explore-search {
    max-width: none;
    flex: 1 1 100%;
  }
  .content-toolbar {
    flex-wrap: wrap;
  }
  .toolbar-right {
    flex: 1 1 100%;
    justify-content: stretch;
  }
}
</style>
