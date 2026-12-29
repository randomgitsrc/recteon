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

  <div v-if="isShareAccess" class="share-watermark">
    Shared by @{{ sharedBy }}
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ExpiresInDialog from '@/components/ExpiresInDialog.vue'
import AddFilesDialog from '@/components/AddFilesDialog.vue'
import LoginDialog from '@/components/LoginDialog.vue'
import EntryOriginAuditPanel from '@/components/EntryOriginAuditPanel.vue'
import type { Entry, EntryAuditEvent, EntryOrigin, OriginSummary } from '@/types'

const props = withDefaults(defineProps<{
  showConfirmDelete: boolean
  deleteMessage: string
  showExpiresInDialog: boolean
  showAddFilesDialog?: boolean
  existingPaths?: string[]
  showLogin: boolean
  isShareAccess: boolean
  slug: string
  isArchived: boolean
  sharedBy: string | null
  showOriginAudit?: boolean
  origin?: EntryOrigin | OriginSummary | null
  initialAuditEvents?: EntryAuditEvent[]
}>(), {
  showAddFilesDialog: false,
  existingPaths: () => [],
  showOriginAudit: false,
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
