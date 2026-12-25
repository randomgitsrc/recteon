<template>
  <div
    class="entry-list-row"
    :class="{ 'entry-list-row--archived': entry.status === 'archived' }"
  >
    <div class="entry-content">
      <a class="entry-title" :href="'/' + entry.slug" @click.prevent="navigateToEntry">
        {{ entry.summary || entry.slug }}
      </a>
      <div class="entry-meta-row">
        <span class="entry-meta">
          <a
            v-if="entry.username"
            class="meta-username"
            :href="'/users/' + entry.username"
            @click.prevent="navigateToUser"
          >@{{ entry.username }}</a>
          <span v-if="entry.username" class="meta-dot"></span>
          <TimeDisplay class="meta-time" :date-str="entry.createdAt" />
          <template v-if="(entry.fileCount ?? 0) >= 2">
            <span class="meta-dot"></span>
            <span>{{ entry.fileCount }} files</span>
          </template>
          <template v-if="showOriginBadge">
            <span class="meta-dot"></span>
            <span
              class="origin-badge"
              data-testid="entry-origin-badge"
              :title="editedByLabel ? `Edited by ${editedByLabel}` : undefined"
            >{{ originLabel }}<span v-if="editedByLabel" class="origin-edited-by" data-testid="entry-edited-by"> · Edited by {{ editedByLabel }}</span></span>
          </template>
        </span>
      </div>
      <div v-if="entry.tags.length" class="entry-tags-row">
        <BaseTag
          v-for="tag in visibleTags"
          :key="tag"
          :href="'/explore?tags=' + encodeURIComponent(tag)"
          @navigate="navigateToTag"
        >{{ tag }}</BaseTag>
        <button
          v-if="remainingTagCount > 0"
          type="button"
          class="tag-overflow"
          tabindex="0"
          :data-tags="entry.tags.join(', ')"
          :aria-label="'All tags: ' + entry.tags.join(', ')"
        >+{{ remainingTagCount }}</button>
      </div>
    </div>
    <div class="entry-right">
      <template v-if="isExempt">
        <div class="star-exempt-block">
          <span class="star-exempt-label" data-testid="star-exempt-label">
            因被 {{ entry.starCount }} 位用户星标，已暂停自动删除
            <button
              type="button"
              class="star-exempt-help"
              data-testid="star-exempt-help"
              aria-label="星标豁免说明"
              @click.stop="showExemptHelp = !showExemptHelp"
            ><HelpCircle :size="12" /></button>
          </span>
          <p v-if="showExemptHelp" class="star-exempt-help-text">被星标的内容不会被自动删除，仅作者可强制删除。</p>
          <button
            type="button"
            class="force-delete"
            data-testid="force-delete"
            @click.stop="showForceConfirm = true"
          >立即删除（强制）</button>
          <div v-if="showForceConfirm" class="force-delete-confirm" data-testid="force-delete-confirm" role="alertdialog" aria-labelledby="force-delete-confirm-desc">
            <p id="force-delete-confirm-desc" class="force-delete-confirm-text">此内容已被 {{ entry.starCount }} 位用户星标，确认删除后这些收藏将变为"作者已删除"。</p>
            <div class="force-delete-confirm-actions">
              <button
                type="button"
                class="confirm__btn confirm__btn--destructive"
                data-testid="confirm-force-delete"
                @click.stop="confirmForceDelete"
              >确认删除</button>
              <button
                type="button"
                class="confirm__btn confirm__btn--cancel"
                @click.stop="showForceConfirm = false"
              >取消</button>
            </div>
          </div>
        </div>
      </template>
      <template v-else>
        <BaseBadge v-if="isExpiredButActive" status="expired" />
        <BaseBadge v-else-if="entry.status === 'archived'" status="archived" />
        <BaseBadge
          v-else-if="visibleTeams.length > 0"
          status="team"
          :label="teamBadgeLabel"
          data-testid="badge-team"
        />
        <BaseBadge v-else-if="isOwner" :status="entry.isPublic ? 'public' : 'private'" />
      </template>
      <div v-if="isOwner" class="entry-actions" @click.stop.prevent>
        <VisibilityMenu
          :entry="entry"
          :teams="teams"
          :variant="variant"
          :disabled="disabled"
          :teams-failed="teamsFailed"
          @select="handleSelectVisibility"
        />
        <button
          type="button"
          class="action-btn delete-btn"
          data-action="delete"
          title="Delete"
          @click="$emit('delete', entry)"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
        </button>
      </div>
    </div>
    <slot name="actions" />
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { HelpCircle } from 'lucide-vue-next'
import type { Entry, Team } from '@/types'
import BaseTag from '@/components/BaseTag.vue'
import BaseBadge from '@/components/BaseBadge.vue'
import TimeDisplay from '@/components/TimeDisplay.vue'
import VisibilityMenu from '@/components/VisibilityMenu.vue'
import type { VisibilityTarget } from '@/utils/visibility-options'
import { isExpired } from '@/utils/expires'
import { formatOriginLabel, formatEditedByLabel } from '@/utils/origin'

const props = withDefaults(defineProps<{
  entry: Entry
  isOwner?: boolean
  currentUsername?: string | null
  teams?: Team[]
  variant?: 'icon' | 'inline' | 'sheet'
  disabled?: boolean
  teamsFailed?: boolean
}>(), {
  isOwner: false,
  currentUsername: null,
  teams: () => [],
  variant: 'icon',
  disabled: false,
  teamsFailed: false,
})

const emit = defineEmits<{
  changeVisibility: [payload: { entry: Entry; target: VisibilityTarget }]
  delete: [entry: Entry]
}>()

const router = useRouter()

function navigateToEntry() {
  router.push(`/${props.entry.slug}`)
}

function navigateToUser() {
  if (props.entry.username) {
    router.push(`/users/${props.entry.username}`)
  }
}

function navigateToTag(href: string) {
  router.push(href)
}

const TAG_LIMIT = 3

const visibleTags = computed(() => props.entry.tags.slice(0, TAG_LIMIT))

const remainingTagCount = computed(() => Math.max(0, props.entry.tags.length - TAG_LIMIT))

const isExpiredButActive = computed(() => isExpired(props.entry))

const visibleTeams = computed(() =>
  props.entry.teams?.length
    ? props.entry.teams
    : (props.entry.team ? [props.entry.team] : [])
)

const teamBadgeLabel = computed(() =>
  `仅团队可见 · ${visibleTeams.value.map(t => t.name || t.slug).join('、')}`
)

const showOriginBadge = computed(() => props.entry.origin !== undefined || props.isOwner)
const originLabel = computed(() => formatOriginLabel(props.entry.origin))
const editedByLabel = computed(() => formatEditedByLabel(props.entry.origin))

const showExemptHelp = ref(false)
const showForceConfirm = ref(false)

const isExempt = computed(() =>
  props.isOwner && props.entry.status === 'archived' && (props.entry.starCount ?? 0) > 0
)

function confirmForceDelete(): void {
  showForceConfirm.value = false
  emit('delete', props.entry)
}

function handleSelectVisibility(target: VisibilityTarget): void {
  emit('changeVisibility', { entry: props.entry, target })
}
</script>

<style scoped>
.entry-list-row {
  display: grid;
  grid-template-columns: 1fr auto;
  align-items: center;
  padding: var(--space-4) var(--space-5);
  border-bottom: 1px solid var(--c-border);
  transition: background var(--transition-fast);
}

.entry-list-row:hover {
  background: var(--c-surface-lower);
}

.entry-content {
  min-width: 0;
}

.entry-title {
  font-size: var(--font-md);
  font-weight: 600;
  color: var(--c-text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  display: block;
  text-decoration: none;
}

.entry-title:hover {
  text-decoration: underline;
}

.entry-title:focus-visible {
  outline: 2px solid var(--c-accent-secondary);
  outline-offset: 2px;
}

.entry-meta-row {
  display: flex;
  align-items: center;
  margin-top: var(--space-1);
}

.entry-tags-row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-top: var(--space-1);
  flex-wrap: wrap;
}

.entry-meta {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
  color: var(--c-text-tertiary);
  font-family: var(--font-sans);
}

.meta-username {
  color: var(--c-text-secondary);
  text-decoration: none;
}

.meta-username:hover {
  text-decoration: underline;
}

.meta-username:focus-visible {
  outline: 2px solid var(--c-accent-secondary);
  outline-offset: 2px;
}

.meta-time {
  cursor: default;
}

.tag-overflow {
  position: relative;
  display: inline-flex;
  align-items: center;
  background: var(--c-tag-bg);
  color: var(--c-text-tertiary);
  border-radius: 6px;
  padding: 4px 10px;
  font-size: var(--font-xs);
  font-family: var(--font-mono);
  border: none;
  cursor: default;
}

.tag-overflow::after {
  content: attr(data-tags);
  position: absolute;
  bottom: calc(100% + 6px);
  left: 50%;
  transform: translateX(-50%);
  background: var(--c-surface);
  border: 1px solid var(--c-border-strong);
  border-radius: var(--radius-md);
  padding: var(--space-2) var(--space-3);
  font-size: var(--font-xs);
  white-space: nowrap;
  box-shadow: var(--shadow-md);
  opacity: 0;
  pointer-events: none;
  transition: opacity var(--transition-fast);
  z-index: 10;
}

.tag-overflow:hover::after,
.tag-overflow:focus::after {
  opacity: 1;
}

.tag-overflow:focus-visible {
  outline: 2px solid var(--c-accent-secondary);
  outline-offset: 2px;
}

.entry-right {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.star-exempt-block {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  align-items: flex-start;
}

.star-exempt-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--font-xs);
  color: var(--c-success);
  font-weight: 500;
  flex-wrap: wrap;
}

.star-exempt-help {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border: none;
  background: var(--c-surface-lower);
  color: var(--c-text-secondary);
  border-radius: 50%;
  font-size: 11px;
  line-height: 1;
  cursor: pointer;
  padding: 0;
}

.star-exempt-help:hover {
  background: var(--c-border);
  color: var(--c-text);
}

.star-exempt-help:focus-visible {
  outline: 2px solid var(--c-accent-secondary);
  outline-offset: 2px;
}

.star-exempt-help-text {
  margin: 0;
  font-size: var(--font-xs);
  color: var(--c-text-secondary);
  line-height: 1.5;
}

.force-delete {
  padding: 3px 10px;
  border-radius: var(--radius-md);
  border: 1px solid var(--c-border);
  background: var(--c-surface);
  color: var(--c-error);
  font-size: var(--font-xs);
  font-weight: 500;
  cursor: pointer;
}

.force-delete:hover {
  background: var(--c-error-surface);
  border-color: var(--c-error);
}

.force-delete:focus-visible {
  outline: 2px solid var(--c-accent-secondary);
  outline-offset: 2px;
}

.force-delete-confirm {
  border: 1px solid var(--c-border-strong);
  border-radius: var(--radius-md);
  padding: var(--space-2) var(--space-3);
  background: var(--c-surface-lower);
  max-width: 320px;
}

.force-delete-confirm-text {
  margin: 0 0 var(--space-2);
  font-size: var(--font-xs);
  color: var(--c-text-secondary);
  line-height: 1.5;
}

.force-delete-confirm-actions {
  display: flex;
  gap: var(--space-2);
}

.confirm__btn {
  padding: 4px 12px;
  border-radius: var(--radius-md);
  font-size: var(--font-xs);
  cursor: pointer;
  border: 1px solid var(--c-border);
  background: var(--c-surface);
  color: var(--c-text);
}

.confirm__btn--destructive {
  background: var(--c-error);
  color: var(--text-on-accent);
  border-color: var(--c-error);
}

.confirm__btn--cancel:hover {
  background: var(--c-surface-lower);
}

.confirm__btn:focus-visible {
  outline: 2px solid var(--c-accent-secondary);
  outline-offset: 2px;
}

.entry-actions {
  display: flex;
  gap: var(--space-1);
}

@media (hover: hover) {
  .entry-actions {
    opacity: 0;
    transition: opacity var(--transition-fast);
  }
  .entry-list-row:hover .entry-actions {
    opacity: 1;
  }
  .entry-list-row:focus-within .entry-actions {
    opacity: 1;
  }
}

.action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: none;
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--c-text-tertiary);
  cursor: pointer;
  padding: 0;
}

.action-btn:hover {
  background: var(--c-border);
  color: var(--c-text);
}

.action-btn:focus-visible {
  outline: 2px solid var(--c-accent);
  outline-offset: 2px;
}

.entry-list-row--archived {
  opacity: 0.6;
}

.entry-list-row--archived:hover {
  opacity: 0.8;
}

.origin-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--c-surface-lower);
  border: 1px solid var(--c-border);
  color: var(--c-text-secondary);
  font-size: 11px;
  font-family: var(--font-mono);
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 640px) {
  .entry-list-row {
    grid-template-columns: 1fr;
    gap: var(--space-2);
  }
  .entry-right {
    justify-content: flex-start;
  }
  .entry-actions {
    opacity: 1;
  }
}
</style>
