<template>
  <ConfirmDialog
    v-model:visible="showConfirmDeleteModel"
    title="Delete Entry"
    :message="deleteMessage"
    confirm-label="Delete"
    variant="destructive"
    @confirm="$emit('confirm-delete')"
    @cancel="$emit('cancel-delete')"
  />

  <ExpiresInDialog
    v-model:visible="showExpiresInDialogModel"
    :entry-slug="slug"
    :is-archived="isArchived"
    @updated="$emit('expires-in-updated')"
  />

  <AddFilesDialog
    v-model:visible="showAddFilesDialogModel"
    :entry-slug="slug"
    :existing-paths="existingPaths"
    @uploaded="$emit('files-uploaded', $event)"
  />

  <LoginDialog v-model:visible="showLoginModel" :allow-registration="true" />

  <EntryOriginAuditPanel
    v-if="origin !== undefined"
    v-model:open="showOriginAuditModel"
    :slug="slug"
    :origin="origin"
    :initial-audit-events="initialAuditEvents"
  />

  <RevisionHistoryDrawer
    v-if="showRevisionHistoryModel"
    v-model:open="showRevisionHistoryModel"
    :slug="slug"
    :entry-uid="entryUid"
    :head-version="headVersion"
    :current-version="resolvedVersion ?? headVersion"
    :audience-generation="audienceGeneration"
    :can-restore="canPublishRevision"
    @select-version="$emit('select-version', $event)"
    @restored="$emit('revision-published', $event)"
  />

  <PublishRevisionDialog
    v-if="showPublishRevisionModel"
    v-model:visible="showPublishRevisionModel"
    :entry-slug="slug"
    :entry-uid="entryUid"
    :head-version="headVersion"
    :audience-generation="audienceGeneration"
    :existing-paths="existingPaths"
    :is-public="isPublic"
    :team-count="teamCount"
    @published="$emit('revision-published', $event)"
    @baseline-refreshed="$emit('baseline-refreshed', $event)"
  />

  <ThreadSidebar
    v-if="showThreadsModel"
    v-model:open="showThreadsModel"
    :slug="slug"
    :head-version="headVersion"
    :resolved-version="resolvedVersion"
    :file-paths="existingPaths"
    :active-file-path="activeFilePath"
    :active-image-url="activeImageUrl"
    :file-image-urls="fileImageUrls"
    :is-mobile="isMobile"
    :composer-preset="composerPreset"
    @select-version="$emit('select-version', $event)"
    @focus-thread="$emit('focus-thread', $event)"
  />

  <div v-if="isShareAccess" class="share-watermark">
    Shared by @{{ sharedBy }}
  </div>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent } from 'vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ExpiresInDialog from '@/components/ExpiresInDialog.vue'
import AddFilesDialog from '@/components/AddFilesDialog.vue'
import LoginDialog from '@/components/LoginDialog.vue'
import EntryOriginAuditPanel from '@/components/EntryOriginAuditPanel.vue'
import type { CreateRevisionResponse, Entry, EntryAuditEvent, EntryOrigin, EntryThread, OriginSummary, ThreadAnchorType } from '@/types'

const RevisionHistoryDrawer = defineAsyncComponent(() => import('@/components/RevisionHistoryDrawer.vue'))
const PublishRevisionDialog = defineAsyncComponent(() => import('@/components/PublishRevisionDialog.vue'))
const ThreadSidebar = defineAsyncComponent(() => import('@/components/ThreadSidebar.vue'))

const props = withDefaults(defineProps<{
  showConfirmDelete: boolean
  deleteMessage: string
  showExpiresInDialog: boolean
  showAddFilesDialog?: boolean
  existingPaths?: string[]
  entryFiles?: Entry['files']
  showLogin: boolean
  isShareAccess: boolean
  slug: string
  isArchived: boolean
  sharedBy: string | null
  showOriginAudit?: boolean
  origin?: EntryOrigin | OriginSummary | null
  initialAuditEvents?: EntryAuditEvent[]
  showRevisionHistory?: boolean
  showPublishRevision?: boolean
  showThreads?: boolean
  activeFilePath?: string | null
  activeFileId?: number | string | null
  isMobile?: boolean
  entryUid?: string | null
  headVersion?: number
  resolvedVersion?: number | null
  audienceGeneration?: number
  canPublishRevision?: boolean
  isPublic?: boolean
  teamCount?: number
  composerPreset?: {
    nonce: number
    anchorType: ThreadAnchorType
    filePath?: string
    startLine?: number
    endLine?: number
  } | null
}>(), {
  showAddFilesDialog: false,
  existingPaths: () => [],
  entryFiles: () => [],
  showOriginAudit: false,
  showRevisionHistory: false,
  showPublishRevision: false,
  showThreads: false,
  activeFilePath: null,
  activeFileId: null,
  isMobile: false,
  entryUid: null,
  headVersion: 0,
  resolvedVersion: null,
  audienceGeneration: 1,
  canPublishRevision: false,
  isPublic: false,
  teamCount: 0,
  composerPreset: null,
})

const emit = defineEmits<{
  'update:show-confirm-delete': [value: boolean]
  'confirm-delete': []
  'cancel-delete': []
  'update:show-expires-in-dialog': [value: boolean]
  'expires-in-updated': []
  'update:show-add-files-dialog': [value: boolean]
  'files-uploaded': [payload: { entry: Entry; addedPaths: string[] }]
  'update:show-login': [value: boolean]
  'update:show-origin-audit': [value: boolean]
  'update:show-revision-history': [value: boolean]
  'update:show-publish-revision': [value: boolean]
  'update:show-threads': [value: boolean]
  'select-version': [version: number]
  'revision-published': [result: CreateRevisionResponse]
  'baseline-refreshed': [newVersion: number]
  'focus-thread': [thread: EntryThread]
}>()

const showConfirmDeleteModel = computed({
  get: () => props.showConfirmDelete,
  set: (v: boolean) => emit('update:show-confirm-delete', v),
})

const showExpiresInDialogModel = computed({
  get: () => props.showExpiresInDialog,
  set: (v: boolean) => emit('update:show-expires-in-dialog', v),
})

const showAddFilesDialogModel = computed({
  get: () => props.showAddFilesDialog,
  set: (v: boolean) => emit('update:show-add-files-dialog', v),
})

const showLoginModel = computed({
  get: () => props.showLogin,
  set: (v: boolean) => emit('update:show-login', v),
})

const showOriginAuditModel = computed({
  get: () => props.showOriginAudit,
  set: (v: boolean) => emit('update:show-origin-audit', v),
})

const showRevisionHistoryModel = computed({
  get: () => props.showRevisionHistory,
  set: (v: boolean) => emit('update:show-revision-history', v),
})

const showPublishRevisionModel = computed({
  get: () => props.showPublishRevision,
  set: (v: boolean) => emit('update:show-publish-revision', v),
})

const IMAGE_EXT_RE = /\.(png|jpe?g|gif|webp|bmp|avif)$/i
const fileImageUrls = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {}
  const v = props.resolvedVersion ?? props.headVersion
  const qs = v && v > 0 ? `?v=${v}` : ''
  for (const f of props.entryFiles ?? []) {
    const key = f.path ?? f.filename
    if (key && f.id && IMAGE_EXT_RE.test(key)) {
      map[key] = `/api/v1/entries/${props.slug}/files/${f.id}/content${qs}`
    }
  }
  return map
})

const activeImageUrl = computed(() => {
  if (!props.activeFileId || !props.activeFilePath || !IMAGE_EXT_RE.test(props.activeFilePath)) return null
  const v = props.resolvedVersion ?? props.headVersion
  const qs = v && v > 0 ? `?v=${v}` : ''
  return `/api/v1/entries/${props.slug}/files/${props.activeFileId}/content${qs}`
})

const showThreadsModel = computed({
  get: () => props.showThreads,
  set: (v: boolean) => emit('update:show-threads', v),
})
</script>

<style scoped>
.share-watermark {
  position: fixed;
  bottom: 16px;
  right: 16px;
  background: var(--c-surface);
  color: var(--c-text-secondary);
  padding: 6px 14px;
  border-radius: 20px;
  font-size: 12px;
  z-index: var(--z-watermark);
  pointer-events: none;
  user-select: none;
}

@media (max-width: 640px) {
  .share-watermark {
    bottom: calc(var(--mobile-bar-height) + env(safe-area-inset-bottom, 0px) + 12px);
  }
}
</style>
