<template>
  <div v-if="isMobile && currentEntry" v-show="!zenMode" class="mobile-bottom-bar" data-testid="mobile-bottom-bar">
    <button
      v-if="isMultiFile"
      :class="['toggle-btn', { active: showFileDrawer }]"
      @click="$emit('toggle-file-drawer')"
      aria-label="Files"
      data-testid="mobile-bar-filetree-btn"
    >
      <FolderIcon :size="16" />
      <span v-if="currentEntry?.files.length" class="toggle-badge">{{ currentEntry.files.length }}</span>
    </button>
    <button
      v-if="isMarkdown && tocHeadings.length > 0"
      :class="['toggle-btn', { active: showTocDrawer }]"
      @click="$emit('toggle-toc-drawer')"
      aria-label="Table of Contents"
      data-testid="mobile-bar-toc-btn"
    >
      <ListIcon :size="16" />
    </button>
    <div class="flex-spacer"></div>
    <StarToggle
      v-if="currentEntry"
      :entry="currentEntry"
      :auth-state="authState"
      testid="mobile-star-toggle"
      @open-login="$emit('open-login')"
      @changed="$emit('star-changed', $event)"
    />
    <button
      v-if="!isBinary && canCopy"
      class="icon-btn"
      @click="$emit('copy-content')"
      aria-label="Copy"
      data-testid="mobile-bar-copy-btn"
    >
      <CopyIcon :size="16" />
    </button>
    <button
      v-if="canAddFiles"
      type="button"
      class="icon-btn"
      data-testid="mobile-bar-add-files-btn"
      aria-label="添加文件"
      @click="$emit('open-add-files')"
    >
      <UploadIcon :size="16" />
    </button>
    <button
      v-if="showThreadsButton"
      type="button"
      class="icon-btn"
      data-testid="mobile-bar-threads-btn"
      aria-label="批注"
      @click="$emit('toggle-threads')"
    >
      <MessageSquareIcon :size="16" />
    </button>
    <button
      v-if="showShareButton"
      class="icon-btn"
      @click="$emit('toggle-share-dialog', !shareDialogOpen)"
      aria-label="Share"
      data-testid="mobile-bar-share-btn"
    >
      <Share2Icon :size="16" />
      <span v-if="activeShareCount && activeShareCount > 0" class="toggle-badge">{{ activeShareCount }}</span>
    </button>
    <ShareDialog
      v-if="showShareButton && slug"
      :open="shareDialogOpen ?? false"
      :entry-slug="slug"
      variant="sheet"
      @update:open="$emit('toggle-share-dialog', $event)"
    />
    <OverflowMenu class="mobile-bar-overflow" :items="mobileOverflowItems" variant="sheet" />
  </div>
</template>

<script setup lang="ts">
import { computed, inject } from 'vue'
import OverflowMenu from '@/components/OverflowMenu.vue'
import type { OverflowMenuItem } from '@/components/OverflowMenu.vue'
import StarToggle from '@/components/StarToggle.vue'
import ShareDialog from '@/components/ShareDialog.vue'
import type { Entry, File, TocHeading, AuthState } from '@/types'
import { ZenModeKey, IsMobileKey } from '@/composables/entryDetailKeys'
import {
  Folder as FolderIcon,
  List as ListIcon,
  Copy as CopyIcon,
  Share2 as Share2Icon,
  Upload as UploadIcon,
  MessageSquare as MessageSquareIcon,
} from 'lucide-vue-next'

const props = defineProps<{
  isMultiFile: boolean
  isMarkdown: boolean
  tocHeadings: TocHeading[]
  isBinary: boolean
  canWrap: boolean
  canCopy: boolean
  canAddFiles?: boolean
  wrapEnabled: boolean
  showFileDrawer: boolean
  showTocDrawer: boolean
  overflowItems: OverflowMenuItem[]
  currentEntry: Entry | null
  sourceViewMode: boolean
  isRichRenderable: boolean
  authState: AuthState
  activeFile?: File | null
  slug?: string
  showThreadsButton?: boolean
  showShareButton?: boolean
  shareDialogOpen?: boolean
  activeShareCount?: number
}>()

const emit = defineEmits<{
  'toggle-file-drawer': []
  'toggle-toc-drawer': []
  'toggle-source-view': []
  'toggle-wrap': []
  'copy-content': []
  'open-add-files': []
  'open-login': []
  'star-changed': [data: { starCount: number; isStarred: boolean }]
  'fullscreen': []
  'toggle-threads': []
  'toggle-share-dialog': [open: boolean]
}>()

const zenMode = inject(ZenModeKey)!
const isMobile = inject(IsMobileKey)!

const mobileOverflowItems = computed<OverflowMenuItem[]>(() => {
  const viewItems: OverflowMenuItem[] = []
  if (props.isRichRenderable) {
    viewItems.push({
      label: props.sourceViewMode ? 'Show rendered view' : 'Show source code',
      icon: props.sourceViewMode ? 'eye' : 'code',
      hint: props.sourceViewMode ? 'Rendered' : 'Source',
      action: () => emit('toggle-source-view'),
    })
  }
  if (!props.isBinary && props.canWrap) {
    viewItems.push({
      label: props.wrapEnabled ? 'Disable line wrap' : 'Enable line wrap',
      icon: 'wrap-text',
      hint: props.wrapEnabled ? 'On' : 'Off',
      action: () => emit('toggle-wrap'),
    })
  }
  if (props.activeFile) {
    viewItems.push({
      label: '全屏阅读',
      icon: 'maximize',
      hint: 'Zen',
      action: () => emit('fullscreen'),
    })
  }
  if (viewItems.length === 0) return props.overflowItems
  if (props.overflowItems.length === 0) return viewItems
  const [firstRest, ...remainingRest] = props.overflowItems
  return [
    ...viewItems,
    { ...firstRest, divider: true },
    ...remainingRest,
  ]
})
</script>

<style scoped>
.mobile-bottom-bar {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: var(--space-1);
  padding: var(--space-1) var(--space-3);
  padding-bottom: calc(var(--space-1) + env(safe-area-inset-bottom, 0px));
  background: var(--c-surface);
  border-top: 1px solid var(--c-border);
  position: fixed;
  bottom: 0;
  left: 0;
  right: 0;
  z-index: var(--z-mobile-bar);
  min-height: var(--mobile-bar-height);
}

.toggle-btn,
.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  position: relative;
  background: none;
  border: none;
  cursor: pointer;
  padding: var(--space-1);
  border-radius: var(--radius-sm);
  color: var(--c-text-secondary);
  min-width: 44px;
  min-height: 44px;
  flex-shrink: 0;
}

.toggle-btn.active {
  color: var(--c-accent);
}

.toggle-badge {
  position: absolute;
  top: 2px;
  right: 2px;
  min-width: 14px;
  height: 14px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--c-accent);
  color: var(--text-on-accent);
  border-radius: 7px;
  padding: 0 4px;
  font-size: 10px;
  font-weight: 600;
  pointer-events: none;
}

.flex-spacer {
  flex: 1;
  min-width: var(--space-1);
}

.mobile-bar-overflow {
  flex-shrink: 0;
}

.mobile-bar-overflow :deep(.overflow-trigger) {
  min-width: 44px;
  min-height: 44px;
}
</style>
