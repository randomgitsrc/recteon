<template>
  <!-- Mobile sticky header -->
  <div v-if="isMobile" v-show="!zenMode" class="mobile-sticky-header">
    <router-link to="/" class="mobile-logo-link" aria-label="Back to home">
      <BrandSymbol :size="24" />
    </router-link>
    <span class="sticky-title two-line">{{ entryTitle }}</span>
    <AuthButton v-if="authState === 'anonymous'" page-type="functional" mobile-override="true" @sign-in="$emit('open-login')" />
    <UserMenu v-else-if="authState === 'authenticated'" />
  </div>

  <!-- Desktop/Tablet header -->
  <header v-if="isDesktop" v-show="!zenMode" class="detail-header">
    <div class="title-row">
      <router-link to="/" class="detail-logo" title="Back to home">
        <BrandSymbol :size="28" />
        <span class="detail-logo-word">Recteon</span>
      </router-link>
      <span class="brand-sep"></span>
      <div class="title-group"><h1 class="title">{{ entryTitle }}</h1></div>
      <div class="actions-area">
        <button v-if="isMultiFile" :class="['toggle-btn', { active: isFileTreeOpen }]" @click="$emit('toggle-file-tree')" aria-label="Toggle file tree" :aria-expanded="isFileTreeOpen">
          <FolderIcon :size="16" />
          <span v-if="currentEntry?.files.length" class="toggle-badge">{{ currentEntry.files.length }}</span>
          <span class="tooltip">Toggle file tree</span>
        </button>
        <button v-if="isMarkdown && tocHeadings.length > 0" :class="['toggle-btn', { active: isTocOpen }]" @click="$emit('toggle-toc')" aria-label="Table of Contents" :aria-expanded="isTocOpen">
          <ListIcon :size="16" /><span class="tooltip">Table of Contents</span>
        </button>
        <button v-if="isRichRenderable" :class="['toggle-btn', { active: sourceViewMode }]" @click="$emit('toggle-source-view')" :aria-label="sourceViewMode ? 'Show rendered view' : 'Show source code'" :aria-pressed="sourceViewMode">
          <CodeIcon v-if="!sourceViewMode" :size="16" />
          <EyeIcon v-else :size="16" />
          <span class="tooltip">{{ sourceViewMode ? 'Render' : 'Source' }}</span>
        </button>
        <StarToggle
          v-if="currentEntry"
          :entry="currentEntry"
          :auth-state="(authState as AuthState)"
          @open-login="$emit('open-login')"
          @changed="$emit('star-changed', $event)"
        />
        <button v-if="currentEntry && activeFile" class="icon-btn" aria-label="全屏阅读" data-testid="detail-fullscreen-btn" @click="$emit('fullscreen')">
          <MaximizeIcon :size="16" /><span class="tooltip">全屏阅读</span>
        </button>
        <span class="action-sep"></span>
        <button v-if="canCopy" class="icon-btn" @click="$emit('copy-content')" aria-label="Copy">
          <CopyIcon :size="16" /><span class="tooltip">Copy</span>
        </button>
        <button
          v-if="canAddFiles"
          type="button"
          class="icon-btn"
          data-testid="detail-add-files-btn"
          aria-label="添加文件"
          @click="$emit('open-add-files')"
        >
          <UploadIcon :size="16" /><span class="tooltip">添加文件</span>
        </button>
        <button v-if="showShareButton" ref="shareBtnRef" class="icon-btn share-btn" @click="$emit('toggle-share-dialog', !shareDialogOpen)" aria-label="Share">
          <Share2Icon :size="16" />
          <span v-if="activeShareCount > 0" class="share-badge">{{ activeShareCount }}</span>
          <span class="tooltip">Share</span>
        </button>
        <ShareDialog
          v-if="showShareButton && !isMobile"
          v-model:open="shareDialogModel"
          :entry-slug="slug"
          :trigger-ref="shareBtnRef"
          :can-manage-links="canManageShareLinks"
          :is-public="isPublic"
          :is-expired="isExpired"
          variant="popover"
        />
        <span class="action-sep"></span>
        <OverflowMenu :items="overflowItems" variant="dropdown" />
        <AuthButton v-if="authState === 'anonymous'" page-type="functional" mobile-override="false" @sign-in="$emit('open-login')" />
    <UserMenu v-else-if="authState === 'authenticated'" />
        <ThemeToggle />
      </div>
    </div>
    <div class="meta-row">
      <router-link v-if="currentEntry?.username" :to="`/users/${currentEntry.username}`" class="entry-owner-link">@{{ currentEntry.username }}</router-link>
      <span class="meta-dot"></span>
      <TimeDisplay v-if="currentEntry" :date-str="currentEntry.createdAt" />
      <template v-if="showOriginAudit">
        <span class="meta-dot"></span>
        <button
          type="button"
          class="origin-meta-btn"
          data-testid="header-origin-audit-btn"
          @click="$emit('open-origin-audit')"
        >
          <HistoryIcon :size="12" />
          <span>{{ originLabel }}</span>
        </button>
      </template>
      <template v-if="currentEntry && (currentEntry.head_version || currentEntry.entry_uid)">
        <span class="meta-dot"></span>
        <VersionBar :slug="currentEntry.slug || slug" :entry-uid="currentEntry.entry_uid" :head-version="currentEntry.head_version" :resolved-version="currentEntry.resolved_version" :is-historical="currentEntry.is_historical" :can-publish="canAddFiles" @select-version="$emit('select-version', $event)" @open-history="$emit('open-revision-history')" @open-publish-revision="$emit('open-publish-revision')" @toggle-threads="$emit('toggle-threads')" @copied-pinned-link="$emit('copied-pinned-link', $event)" />
      </template>
      <template v-if="currentEntry?.status === 'archived'"><span class="meta-dot"></span><span class="status-tag">Archived</span></template>
      <template v-else-if="isExpiredButActive"><span class="meta-dot"></span><span class="status-tag" style="color:var(--c-warning)">Expired</span></template>
      <template v-else-if="currentEntry?.expiresAt"><span class="meta-dot"></span><span>Expires {{ formatExpiresIn(currentEntry.expiresAt) }}</span></template>
      <span class="meta-sep"></span>
      <template v-if="currentEntry?.readStats"><span>{{ currentEntry.readStats.totalCount }} read{{ currentEntry.readStats.totalCount !== 1 ? 's' : '' }}</span><span class="meta-dot"></span></template>
      <VisibilityMenu
        v-if="currentEntry && isOwner"
        :entry="currentEntry"
        :teams="teams"
        :variant="variant"
        :disabled="visibilityDisabled"
        :teams-failed="teamsFailed"
        @select="$emit('select-visibility', $event)"
      />
      <template v-for="team in entryTeams" :key="team.slug">
        <span class="detail-team-chip" :data-testid="`detail-team-badge-${team.slug}`">
          <span class="detail-team-label">仅团队可见 · {{ team.name || team.slug }}</span>
          <button
            v-if="ownedTeamSlugs.includes(team.slug)"
            type="button"
            class="detail-team-remove"
            :data-testid="`remove-from-team-${team.slug}`"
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
  </header>
</template>

<script setup lang="ts">
import BrandSymbol from "@/components/BrandSymbol.vue"
import { inject, ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { formatExpiresIn } from '@/utils/expires'
import { formatOriginLabel } from '@/utils/origin'
import OverflowMenu from '@/components/OverflowMenu.vue'
import type { OverflowMenuItem } from '@/components/OverflowMenu.vue'
import ShareDialog from '@/components/ShareDialog.vue'
import ThemeToggle from '@/components/ThemeToggle.vue'
import AuthButton from '@/components/AuthButton.vue'
import UserMenu from '@/components/UserMenu.vue'
import BaseTag from '@/components/BaseTag.vue'
import StarToggle from '@/components/StarToggle.vue'
import TimeDisplay from '@/components/TimeDisplay.vue'
import VisibilityMenu from '@/components/VisibilityMenu.vue'
import VersionBar from '@/components/VersionBar.vue'
import type { Entry, File, TocHeading, AuthState, Team } from '@/types'
import type { VisibilityTarget } from '@/utils/visibility-options'
import { ZenModeKey, IsMobileKey } from '@/composables/entryDetailKeys'
import {
  Folder as FolderIcon,
  List as ListIcon,
  Copy as CopyIcon,
  Share2 as Share2Icon,
  Code as CodeIcon,
  Eye as EyeIcon,
  Maximize as MaximizeIcon,
  History as HistoryIcon,
  Upload as UploadIcon,
} from 'lucide-vue-next'

const props = withDefaults(defineProps<{
  entryTitle: string
  isExpiredButActive: boolean
  isFileTreeOpen: boolean
  isTocOpen: boolean
  isMarkdown: boolean
  tocHeadings: TocHeading[]
  isMultiFile: boolean
  canCopy: boolean
  canAddFiles?: boolean
  showShareButton: boolean
  shareDialogOpen: boolean
  activeShareCount: number
  overflowItems: OverflowMenuItem[]
  authState: string
  currentEntry: Entry | null
  slug: string
  teams?: Team[]
  teamsFailed?: boolean
  isOwner?: boolean
  ownedTeamSlugs?: string[]
  variant?: 'icon' | 'inline' | 'sheet'
  sourceViewMode?: boolean
  isRichRenderable?: boolean
  visibilityDisabled?: boolean
  activeFile?: File | null
  showOriginAudit?: boolean
  canManageShareLinks?: boolean
  isPublic?: boolean
  isExpired?: boolean
}>(), {
  canAddFiles: false,
  teams: () => [],
  teamsFailed: false,
  isOwner: false,
  ownedTeamSlugs: () => [],
  variant: 'inline',
  sourceViewMode: false,
  isRichRenderable: false,
  visibilityDisabled: false,
  activeFile: null,
  showOriginAudit: false,
  canManageShareLinks: true,
  isPublic: false,
  isExpired: false,
})

const emit = defineEmits<{
  'toggle-file-tree': []
  'toggle-toc': []
  'toggle-source-view': []
  'copy-content': []
  'open-add-files': []
  'toggle-share-dialog': [value: boolean]
  'open-login': []
  'star-changed': [data: { starCount: number; isStarred: boolean }]
  'select-visibility': [target: VisibilityTarget]
  'remove-from-team': [teamSlug: string]
  'fullscreen': []
  'open-origin-audit': []
  'select-version': [version: number]
  'open-revision-history': []
  'open-publish-revision': []
  'toggle-threads': []
  'copied-pinned-link': [url: string]
}>()

const zenMode = inject(ZenModeKey)!
const isMobile = inject(IsMobileKey)!
const isDesktop = computed(() => !isMobile.value)

const originLabel = computed(() => formatOriginLabel(props.currentEntry?.origin))

const entryTeams = computed(() =>
  props.currentEntry?.teams?.length
    ? props.currentEntry.teams
    : (props.currentEntry?.team ? [props.currentEntry.team] : [])
)

const router = useRouter()

const shareBtnRef = ref<HTMLElement>()

const shareDialogModel = computed({
  get: () => props.shareDialogOpen,
  set: (v: boolean) => emit('toggle-share-dialog', v),
})

function navigateToTag(href: string) {
  router.push(href)
}
</script>

<style scoped>
.mobile-sticky-header { display: flex; align-items: center; gap: var(--space-2); padding: var(--space-2) var(--space-3); background: var(--c-surface); border-bottom: 1px solid var(--c-border); position: sticky; top: 0; z-index: var(--z-sticky); }
.mobile-logo-link { display: inline-flex; flex-shrink: 0; }
.sticky-title { flex: 1; font-size: var(--font-sm); font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.detail-header { background: var(--c-surface); border-bottom: 1px solid var(--c-border); padding: var(--space-3) var(--space-5); }
.title-row { display: flex; align-items: center; gap: var(--space-3); }
.detail-logo { display: inline-flex; align-items: center; gap: var(--space-2); text-decoration: none; flex-shrink: 0; }
.detail-logo-word { font-size: 20px; font-weight:600; color: var(--c-text); letter-spacing: -0.02em; }
.brand-sep { width: 1px; height: 24px; background: var(--c-border); }
.title-group { flex: 1; display: flex; flex-direction: column; min-width: 0; }
.title-group .title { margin: 0; padding: 0; }
.actions-area { display: flex; align-items: center; gap: var(--space-1); flex-shrink: 0; }
.toggle-btn { display: inline-flex; align-items: center; position: relative; background: none; border: none; cursor: pointer; padding: var(--space-1); border-radius: var(--radius-sm); color: var(--c-text-secondary); transition: all var(--transition-fast); }
.toggle-btn:hover { background: var(--c-surface-lower); color: var(--c-text); }
.toggle-btn.active { background: var(--c-accent-surface); color: var(--c-accent); }
.toggle-badge { position: absolute; top: -2px; right: -2px; min-width: 14px; height: 14px; display: flex; align-items: center; justify-content: center; background: var(--c-accent); color: var(--text-on-accent); border-radius: 7px; padding: 0 4px; font-size: 10px; font-weight: 600; }
.action-sep { width: 1px; height: 16px; background: var(--c-border); }
.icon-btn { display: inline-flex; align-items: center; position: relative; background: none; border: none; cursor: pointer; padding: var(--space-1); border-radius: var(--radius-sm); color: var(--c-text-secondary); text-decoration: none; transition: all var(--transition-fast); }
.icon-btn:hover { background: var(--c-surface-lower); color: var(--c-text); }
.tooltip { position: absolute; bottom: -28px; left: 50%; transform: translateX(-50%); background: var(--c-surface-lower); color: var(--c-text); padding: 2px 6px; border-radius: var(--radius-sm); font-size: 11px; white-space: nowrap; opacity: 0; pointer-events: none; transition: opacity var(--transition-fast); }
.icon-btn:hover .tooltip, .toggle-btn:hover .tooltip { opacity: 1; }
.share-btn { position: relative; }
.share-badge { position: absolute; top: -4px; right: -4px; min-width: 16px; height: 16px; display: flex; align-items: center; justify-content: center; line-height: 1; pointer-events: none; background: var(--c-accent); color: var(--text-on-accent); border-radius: 6px; padding: 2px 6px; font-size: 11px; font-family: var(--font-mono); }
.meta-row { display: flex; align-items: center; gap: var(--space-1); margin-top: var(--space-2); font-size: var(--font-xs); color: var(--c-text-secondary); flex-wrap: wrap; }
.entry-owner-link { font-size: 12px; color: var(--c-accent); text-decoration: none; font-family: var(--font-mono); }
.entry-owner-link:hover { text-decoration: underline; }
.origin-meta-btn { display: inline-flex; align-items: center; gap: 4px; padding: 1px 6px; border: 1px solid var(--c-border); border-radius: 4px; background: var(--c-surface-lower); color: var(--c-text-secondary); font-size: 11px; font-family: var(--font-mono); cursor: pointer; transition: all var(--transition-fast); }
.origin-meta-btn:hover { color: var(--c-text); border-color: var(--c-border-strong); }
.meta-dot { width: 3px; height: 3px; border-radius: 50%; background: var(--c-text-tertiary); flex-shrink: 0; }
.status-tag { font-size: 10px; padding: 1px 6px; border-radius: 4px; background: var(--c-tag-bg); color: var(--c-text-tertiary); }
.detail-team-chip { display: inline-flex; align-items: center; gap: 6px; padding: 1px 8px; border-radius: 999px; background: var(--c-accent-surface); color: var(--c-accent); font-size: 11px; font-weight: 500; }
.detail-team-remove { border: none; background: transparent; color: var(--c-error); font-size: 11px; font-weight: 500; padding: 0 2px; cursor: pointer; text-decoration: underline; }
.detail-team-remove:hover { opacity: 0.8; }
</style>
