<template>
  <div class="meta-tags-bar" data-testid="meta-tags-bar">
    <router-link v-if="currentEntry?.username" :to="`/users/${currentEntry.username}`" class="owner-link">@{{ currentEntry.username }}</router-link>
    <span class="meta-dot"></span>
    <TimeDisplay v-if="currentEntry" :date-str="currentEntry.createdAt" />
    <span class="meta-sep"></span>
    <template v-if="currentEntry?.readStats"><span>{{ currentEntry.readStats.totalCount }} read{{ currentEntry.readStats.totalCount !== 1 ? 's' : '' }}</span><span class="meta-dot"></span></template>
    <VisibilityMenu
      v-if="currentEntry && isOwner"
      :entry="currentEntry"
      :teams="teams"
      :variant="variant"
      :disabled="disabled"
      :teams-failed="teamsFailed"
      @select="$emit('select', $event)"
    />
    <template v-for="team in entryTeams" :key="team.slug">
      <span class="mobile-team-chip" :data-testid="`mobile-detail-team-badge-${team.slug}`">
        <span class="mobile-team-label">仅团队可见 · {{ team.name || team.slug }}</span>
        <button
          v-if="ownedTeamSlugs.includes(team.slug)"
          type="button"
          class="mobile-team-remove"
          :data-testid="`mobile-remove-from-team-${team.slug}`"
          title="从团队移除"
          @click="$emit('remove-from-team', team.slug)"
        >从团队移除</button>
      </span>
    </template>
    <BaseTag
      v-for="tag in currentEntry?.tags ?? []"
      :key="tag"
      :href="'/explore?tags=' + encodeURIComponent(tag)"
      @navigate="navigateToTag"
    >{{ tag }}</BaseTag>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import BaseTag from '@/components/BaseTag.vue'
import TimeDisplay from '@/components/TimeDisplay.vue'
import VisibilityMenu from '@/components/VisibilityMenu.vue'
import type { Entry, Team } from '@/types'
import type { VisibilityTarget } from '@/utils/visibility-options'

const props = withDefaults(defineProps<{
  currentEntry: Entry | null
  teams: Team[]
  teamsFailed: boolean
  isOwner: boolean
  ownedTeamSlugs?: string[]
  variant?: 'icon' | 'inline' | 'sheet'
  disabled?: boolean
}>(), {
  ownedTeamSlugs: () => [],
  variant: 'sheet',
  disabled: false,
})

defineEmits<{
  select: [target: VisibilityTarget]
  'remove-from-team': [teamSlug: string]
}>()

const entryTeams = computed(() =>
  props.currentEntry?.teams?.length
    ? props.currentEntry.teams
    : (props.currentEntry?.team ? [props.currentEntry.team] : [])
)

const router = useRouter()

function navigateToTag(href: string) {
  router.push(href)
}
</script>

<style scoped>
.meta-tags-bar { display: flex; align-items: center; gap: var(--space-1); padding: var(--space-4) var(--space-4); background: var(--c-surface); border-bottom: 1px solid var(--c-border); font-size: var(--font-xs); color: var(--c-text-secondary); flex-wrap: wrap; overflow-x: visible; white-space: normal; }
.owner-link { color: var(--c-accent); text-decoration: none; font-family: var(--font-mono); font-size: 12px; }
.meta-dot { width: 3px; height: 3px; border-radius: 50%; background: var(--c-text-tertiary); flex-shrink: 0; }
.mobile-team-chip { display: inline-flex; align-items: center; gap: 6px; padding: 2px 8px; border-radius: 999px; background: var(--c-accent-surface); color: var(--c-accent); font-size: 11px; font-weight: 500; }
.mobile-team-remove { border: none; background: transparent; color: var(--c-error); font-size: 11px; font-weight: 500; padding: 0 2px; cursor: pointer; text-decoration: underline; }
</style>
