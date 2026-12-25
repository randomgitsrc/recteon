<template>
  <div class="visibility-menu-root" ref="rootRef">
    <button
      ref="triggerRef"
      type="button"
      class="visibility-toggle"
      :class="`visibility-toggle--${variant}`"
      data-testid="visibility-toggle"
      :disabled="disabled"
      :aria-disabled="disabled ? 'true' : undefined"
      aria-haspopup="true"
      :aria-expanded="isOpen"
      :aria-label="`Visibility: ${statusLabel}`"
      @click="toggle"
      @keydown.enter.prevent="openMenu"
      @keydown.space.prevent="openMenu"
    >
      <component :is="stateIcon" :size="iconSize" />
      <span v-if="variant === 'inline'" class="visibility-toggle__label">{{ statusLabel }}</span>
    </button>

    <Teleport to="body">
      <div v-if="isOpen" class="visibility-layer">
        <div v-if="variant === 'sheet'" class="visibility-backdrop" @click="close"></div>
        <div
          ref="panelRef"
          class="visibility-panel"
          :class="`visibility-panel--${variant}`"
          :style="variant === 'sheet' ? undefined : panelStyle"
          data-testid="visibility-menu"
          role="menu"
        >
          <div v-if="variant === 'sheet'" class="visibility-sheet-header">
            <span class="visibility-sheet-title">可见性</span>
            <button type="button" class="visibility-sheet-close" aria-label="Close" @click="close">
              <XIcon :size="20" />
            </button>
          </div>

          <div class="visibility-panel-body">
            <button
              v-if="showPublic"
              type="button"
              class="visibility-item"
              data-testid="visibility-item-public"
              role="menuitem"
              @click="choose({ kind: 'public' })"
            >
              <GlobeIcon :size="16" />
              <span class="visibility-item-label">Public</span>
            </button>

            <button
              v-if="showPrivate"
              type="button"
              class="visibility-item"
              data-testid="visibility-item-private"
              role="menuitem"
              @click="choose({ kind: 'private' })"
            >
              <LockIcon :size="16" />
              <span class="visibility-item-label">Private</span>
            </button>

            <button
              v-if="showTeam"
              type="button"
              class="visibility-item"
              data-testid="visibility-item-team"
              role="menuitem"
              aria-haspopup="true"
              :aria-expanded="isTeamSubmenuOpen"
              :disabled="teamsFailed || disabled"
              :title="teamsFailed ? '团队列表加载失败' : undefined"
              @click="toggleTeamSubmenu"
            >
              <UsersIcon :size="16" />
              <span class="visibility-item-label">{{ teamsFailed ? '团队列表加载失败' : 'Team' }}</span>
              <ChevronRightIcon
                v-if="!teamsFailed"
                :size="14"
                class="visibility-item-caret"
                :class="{ 'is-open': isTeamSubmenuOpen }"
              />
            </button>

            <div
              v-if="isTeamSubmenuOpen"
              class="visibility-submenu"
              data-testid="visibility-team-submenu"
              role="group"
              aria-label="选择可见团队"
            >
              <div class="visibility-multi-team">
                <div class="visibility-multi-title">选择可见团队（支持多选）</div>
                <label
                  v-for="team in teams"
                  :key="team.slug"
                  class="visibility-multi-row"
                >
                  <input
                    type="checkbox"
                    :checked="checkedTeamSlugs.includes(team.slug)"
                    :data-testid="`visibility-team-check-${team.slug}`"
                    :disabled="disabled"
                    @change="toggleCheckedTeam(team.slug)"
                  />
                  <span class="visibility-multi-name">{{ team.name }}</span>
                </label>
                <button
                  type="button"
                  class="visibility-apply-btn"
                  data-testid="visibility-teams-apply"
                  :disabled="disabled || checkedTeamSlugs.length === 0"
                  @click="applyMultiTeams"
                >应用所选团队 ({{ checkedTeamSlugs.length }})</button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <ConfirmDialog
      :visible="isConfirming"
      variant="primary"
      title="Make this entry public?"
      message="Anyone with the link will be able to view this entry. Team visibility will be removed."
      confirm-label="Make public"
      @confirm="handleConfirm"
      @cancel="handleCancel"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  Globe as GlobeIcon,
  Lock as LockIcon,
  Users as UsersIcon,
  ChevronRight as ChevronRightIcon,
  X as XIcon,
} from 'lucide-vue-next'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import { buildVisibilityOptions, visibilityStatusLabel, type VisibilityTarget } from '@/utils/visibility-options'
import { needsConfirm } from '@/utils/visibility-target'
import type { Entry, Team } from '@/types'

const props = withDefaults(
  defineProps<{
    entry: Entry
    teams: Team[]
    variant?: 'icon' | 'inline' | 'sheet'
    disabled?: boolean
    teamsFailed?: boolean
  }>(),
  {
    variant: 'icon',
    disabled: false,
    teamsFailed: false,
  },
)

const emit = defineEmits<{
  select: [target: VisibilityTarget]
  'confirm-cancel': []
}>()

const isOpen = ref(false)
const isTeamSubmenuOpen = ref(false)
const checkedTeamSlugs = ref<string[]>([])
const pendingTarget = ref<VisibilityTarget | null>(null)
const triggerRef = ref<HTMLButtonElement | null>(null)
const rootRef = ref<HTMLElement | null>(null)
const panelRef = ref<HTMLElement | null>(null)
const panelPos = ref({ top: 0, bottom: 0, right: 0, flipUp: false })

const statusLabel = computed(() => visibilityStatusLabel(props.entry))
const currentTeamSlug = computed(() => props.entry.team?.slug ?? null)
const options = computed(() =>
  buildVisibilityOptions({
    isPublic: props.entry.isPublic,
    currentTeamSlug: currentTeamSlug.value,
    teams: props.teams,
    teamsFailed: props.teamsFailed,
  }),
)
const showPublic = computed(() => options.value.items.some(i => i.kind === 'public'))
const showPrivate = computed(() => options.value.items.some(i => i.kind === 'private'))
const showTeam = computed(() => options.value.items.some(i => i.kind === 'team'))

const isConfirming = computed(() => pendingTarget.value !== null)

const stateIcon = computed(() => {
  if ((props.entry.teams?.length ?? 0) > 0 || Boolean(props.entry.team)) return UsersIcon
  return props.entry.isPublic ? GlobeIcon : LockIcon
})
const iconSize = computed(() => (props.variant === 'inline' ? 14 : 16))

const panelStyle = computed(() => {
  const margin = 8
  const panelWidth = Math.min(240, Math.max(180, window.innerWidth - margin * 2))
  const desiredRight = window.innerWidth - panelPos.value.right
  const maxRight = Math.max(margin, window.innerWidth - panelWidth - margin)
  const clampedRight = Math.min(Math.max(margin, desiredRight), maxRight)
  if (panelPos.value.flipUp) {
    return {
      position: 'fixed' as const,
      bottom: `${Math.max(margin, window.innerHeight - panelPos.value.top + 4)}px`,
      right: `${clampedRight}px`,
      width: `${panelWidth}px`,
    }
  }
  return {
    position: 'fixed' as const,
    top: `${Math.max(margin, panelPos.value.bottom + 4)}px`,
    right: `${clampedRight}px`,
    width: `${panelWidth}px`,
  }
})

function updatePanelPosition() {
  if (props.variant === 'sheet' || !triggerRef.value) return
  const rect = triggerRef.value.getBoundingClientRect()
  const estimatedHeight = panelRef.value?.scrollHeight || (isTeamSubmenuOpen.value ? 320 : 180)
  const availableBelow = window.innerHeight - rect.bottom - 12
  const availableAbove = rect.top - 12
  const flipUp = availableBelow < Math.min(estimatedHeight, 320) && availableAbove > availableBelow
  panelPos.value = { top: rect.top, bottom: rect.bottom, right: rect.right, flipUp }
}

function seedCheckedTeams() {
  if (props.entry.teams && props.entry.teams.length > 0) {
    checkedTeamSlugs.value = props.entry.teams.map(t => t.slug)
  } else if (props.entry.team) {
    checkedTeamSlugs.value = [props.entry.team.slug]
  } else {
    checkedTeamSlugs.value = []
  }
}

function toggleCheckedTeam(slug: string) {
  if (checkedTeamSlugs.value.includes(slug)) {
    checkedTeamSlugs.value = checkedTeamSlugs.value.filter(s => s !== slug)
  } else {
    checkedTeamSlugs.value = [...checkedTeamSlugs.value, slug]
  }
}

function applyMultiTeams() {
  if (props.disabled || checkedTeamSlugs.value.length === 0) return
  const teamNames = checkedTeamSlugs.value.map(
    slug => props.teams.find(t => t.slug === slug)?.name ?? slug,
  )
  choose({ kind: 'teams', teamSlugs: [...checkedTeamSlugs.value], teamNames })
}

function toggle() {
  if (props.disabled) return
  isOpen.value = !isOpen.value
  if (!isOpen.value) isTeamSubmenuOpen.value = false
}

function openMenu() {
  if (props.disabled) return
  isOpen.value = true
}

function close() {
  isOpen.value = false
  isTeamSubmenuOpen.value = false
  triggerRef.value?.focus()
}

function toggleTeamSubmenu() {
  if (props.disabled || props.teamsFailed) return
  isTeamSubmenuOpen.value = !isTeamSubmenuOpen.value
  if (isTeamSubmenuOpen.value) seedCheckedTeams()
  nextTick(updatePanelPosition)
}

function choose(target: VisibilityTarget) {
  if (props.disabled) return
  isOpen.value = false
  isTeamSubmenuOpen.value = false
  if (needsConfirm(target)) {
    pendingTarget.value = target
    return
  }
  emit('select', target)
}

function handleConfirm() {
  const target = pendingTarget.value
  pendingTarget.value = null
  if (target) emit('select', target)
}

function handleCancel() {
  pendingTarget.value = null
  isOpen.value = true
  emit('confirm-cancel')
  nextTick(() => {
    updatePanelPosition()
    triggerRef.value?.focus()
  })
}

function handlePointerDown(e: MouseEvent) {
  if (!isOpen.value) return
  const target = e.target as Node
  if (rootRef.value?.contains(target) || panelRef.value?.contains(target)) return
  close()
}

function handleKeydown(e: KeyboardEvent) {
  if (!isOpen.value) return
  if (e.key === 'Escape') {
    if (isTeamSubmenuOpen.value) {
      isTeamSubmenuOpen.value = false
      nextTick(updatePanelPosition)
      return
    }
    close()
    return
  }
  if (e.key === 'Tab' && panelRef.value) {
    const focusable = panelRef.value.querySelectorAll<HTMLElement>(
      'button:not(:disabled), input:not(:disabled), [tabindex]:not([tabindex="-1"])',
    )
    if (!focusable.length) {
      close()
      return
    }
    const first = focusable[0]
    const last = focusable[focusable.length - 1]
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault()
      close()
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault()
      close()
    }
  }
}

function handleWindowScroll(e: Event) {
  if (!isOpen.value || props.variant === 'sheet') return
  if (e.target instanceof Node && panelRef.value?.contains(e.target)) return
  updatePanelPosition()
}

function handleWindowResize() {
  if (isOpen.value && props.variant !== 'sheet') {
    updatePanelPosition()
  }
}

watch(isOpen, async (open) => {
  if (open && props.variant !== 'sheet') {
    await nextTick()
    updatePanelPosition()
  }
})

onMounted(() => {
  document.addEventListener('mousedown', handlePointerDown)
  document.addEventListener('keydown', handleKeydown)
  window.addEventListener('scroll', handleWindowScroll, true)
  window.addEventListener('resize', handleWindowResize)
})

onUnmounted(() => {
  document.removeEventListener('mousedown', handlePointerDown)
  document.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('scroll', handleWindowScroll, true)
  window.removeEventListener('resize', handleWindowResize)
})
</script>

<style scoped>
.visibility-menu-root {
  position: relative;
  display: inline-flex;
}

.visibility-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: var(--space-1);
  padding: 2px 6px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--c-text-secondary);
  font-size: var(--font-sm);
  cursor: pointer;
  white-space: nowrap;
}

.visibility-toggle:hover {
  background: var(--c-surface-lower);
  color: var(--c-text);
}

.visibility-toggle:focus-visible {
  outline: 2px solid var(--c-accent);
  outline-offset: 2px;
}

.visibility-toggle:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.visibility-toggle--icon {
  padding: 0;
}

.visibility-layer {
  display: contents;
}

.visibility-panel {
  min-width: 180px;
  background: var(--c-surface);
  border: 1px solid var(--c-border-strong);
  border-radius: 8px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.16);
  display: flex;
  flex-direction: column;
}

.visibility-panel--icon,
.visibility-panel--inline {
  z-index: var(--z-dropdown);
  max-height: min(420px, calc(100vh - 24px));
  padding: var(--space-1) 0;
}

.visibility-panel-body {
  overflow-y: auto;
  flex: 1;
  min-height: 0;
}

.visibility-item {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  width: 100%;
  min-height: 36px;
  padding: 8px 12px;
  border: none;
  background: transparent;
  color: var(--c-text);
  font-size: var(--font-sm);
  text-align: left;
  cursor: pointer;
}

.visibility-item:hover {
  background: var(--c-surface-lower);
}

.visibility-item:focus-visible {
  outline: 2px solid var(--c-accent);
  outline-offset: -2px;
}

.visibility-item:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.visibility-item-label {
  flex: 1;
}

.visibility-item-caret {
  color: var(--c-text-tertiary);
  transition: transform var(--transition-fast);
}

.visibility-item-caret.is-open {
  transform: rotate(90deg);
}

.visibility-submenu {
  border-top: 1px solid var(--c-border);
  margin-top: var(--space-1);
  padding-top: var(--space-1);
}

.visibility-multi-team {
  padding: var(--space-2) 12px var(--space-2);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.visibility-multi-title {
  font-size: 11px;
  color: var(--c-text-tertiary);
}

.visibility-multi-row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  min-height: 32px;
  font-size: var(--font-sm);
  color: var(--c-text);
  cursor: pointer;
}

.visibility-multi-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.visibility-apply-btn {
  margin-top: 2px;
  padding: 8px 10px;
  border-radius: 6px;
  border: 1px solid var(--c-accent);
  background: var(--c-accent);
  color: var(--text-on-accent);
  font-size: var(--font-xs);
  font-weight: 600;
  cursor: pointer;
}

.visibility-apply-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.visibility-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.45);
  z-index: var(--z-sheet-backdrop);
}

.visibility-panel--sheet {
  position: fixed;
  bottom: 0;
  left: 0;
  right: 0;
  z-index: var(--z-sheet);
  min-width: 0;
  max-height: 75vh;
  border-radius: 16px 16px 0 0;
  padding: 0 0 calc(var(--space-2) + env(safe-area-inset-bottom, 0px));
  box-shadow: 0 -4px 24px rgba(0, 0, 0, 0.2);
}

.visibility-panel--sheet .visibility-item {
  min-height: 48px;
  padding: 12px 16px;
}

.visibility-panel--sheet .visibility-multi-team {
  padding: var(--space-2) 16px var(--space-3);
}

.visibility-panel--sheet .visibility-multi-row {
  min-height: 44px;
}

.visibility-panel--sheet .visibility-apply-btn {
  min-height: 44px;
  font-size: var(--font-sm);
}

.visibility-sheet-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px 8px;
  border-bottom: 1px solid var(--c-border);
  flex-shrink: 0;
}

.visibility-sheet-title {
  font-size: var(--font-md);
  font-weight: 600;
}

.visibility-sheet-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--c-text-secondary);
  cursor: pointer;
}

.visibility-sheet-close:hover {
  background: var(--c-surface-lower);
  color: var(--c-text);
}

.visibility-sheet-close:focus-visible {
  outline: 2px solid var(--c-accent);
  outline-offset: 2px;
}

@media (max-width: 640px) {
  .visibility-toggle {
    min-width: 44px;
    min-height: 44px;
  }
}
</style>
