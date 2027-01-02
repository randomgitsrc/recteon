<template>
  <div class="entry-detail" :class="{ 'zen-mode': zenMode }">
    <span class="sr-only" aria-live="polite">{{ zenAriaText }}</span>

    <EntryDetailHeader
      :entry-title="entryTitle" :is-expired-but-active="isExpiredButActive"
      :is-file-tree-open="isFileTreeOpen" :is-toc-open="isTocOpen"
      :is-markdown="isMarkdown" :toc-headings="tocHeadings"
      :is-multi-file="entryDetailStore.isMultiFile" :can-copy="entryDetailStore.canCopy"
      :can-add-files="canAddFiles" :show-threads-button="showThreadsButton"
      :show-share-button="showShareButton" :share-dialog-open="shareDialogOpen"
      :active-share-count="activeShareCount" :overflow-items="overflowItems"
      :auth-state="authState" :current-entry="currentEntry" :slug="slug"
      :teams="allTeams" :teams-failed="teamsFailed" :is-owner="isOwner"
      :owned-team-slugs="ownedTeamSlugs"
      :variant="isMobile ? 'sheet' : 'inline'" :visibility-disabled="visibilityDisabled"
      :source-view-mode="sourceViewMode" :is-rich-renderable="isRichRenderable" :active-file="activeFile"
      :show-origin-audit="showOriginAudit" :can-manage-share-links="canManageShareLinks"
      :is-public="isPublicEntry" :is-expired="isExpiredButActive"
      @toggle-file-tree="isFileTreeOpen = !isFileTreeOpen" @toggle-toc="toggleToc"
      @toggle-source-view="sourceViewMode = !sourceViewMode" @copy-content="copyContent"
      @open-add-files="showAddFilesDialog = true"
      @toggle-share-dialog="shareDialogOpen = $event" @open-login="showLogin = true"
      @star-changed="handleStarChanged" @select-visibility="handleVisibilitySelect"
      @remove-from-team="handleRemoveFromTeam"
      @fullscreen="handleFullscreen" @open-origin-audit="showOriginAuditDialog = true"
      @select-version="handleSelectVersion" @open-revision-history="showRevisionHistory = true"
      @open-publish-revision="showPublishRevision = true" @toggle-threads="showThreads = !showThreads" @copied-pinned-link="toast.show('已复制固定链接', 'success')"
    />

    <EntryDetailBanners
      :is-expired-but-active="isExpiredButActive" :is-archived="currentEntry?.status === 'archived'"
      :is-owner="authStore.isOwner(currentEntry?.ownerId ?? null)"
      :is-historical="Boolean(currentEntry?.is_historical)"
      :resolved-version="currentEntry?.resolved_version ?? null" :head-version="currentEntry?.head_version ?? 0"
      @show-expires-in-dialog="actions.showExpiresInDialog.value = true"
      @view-latest-version="handleViewLatestVersion"
    />

    <EntryDetailContent
      :is-file-tree-open="isFileTreeOpen" :is-toc-open="isTocOpen"
      :show-file-drawer="showFileDrawer" :show-toc-drawer="showTocDrawer"
      :current-entry="currentEntry" :active-file="activeFile"
      :file-content="fileContent" :file-loading="entryDetailStore.loading"
      :file-error="entryDetailStore.error" :share-error-state="shareErrorState"
      :slug="slug" :is-markdown="isMarkdown" :is-html="isHtml"
      :is-csv="isCsv" :is-tsv="isTsv" :is-json="isJson" :is-yaml="isYaml"
      :is-xml="isXml" :is-svg="isSvg" :is-image="isImage" :is-binary="isBinary"
      :path-map="pathMap" :toc-headings="tocHeadings" :sibling-file-ids="siblingFileIds"
      :wrap-enabled="entryDetailStore.wrapEnabled" :can-wrap="entryDetailStore.canWrap"
      :is-multi-file="entryDetailStore.isMultiFile" :source-view-mode="sourceViewMode"
      :teams="allTeams" :teams-failed="teamsFailed" :is-owner="isOwner"
      :owned-team-slugs="ownedTeamSlugs"
      :variant="isMobile ? 'sheet' : 'inline'" :visibility-disabled="visibilityDisabled"
      :download-file="downloadFile" :download-pack="downloadPack"
      :annotatable="showThreadsButton" :highlighted-lines="activeHighlightedLines" :highlighted-rect="activeHighlightedRect"
      :current-version="currentVersionNumber" :share-token="activeShareToken"
      @select-file="entryDetailStore.selectFile" @navigate-file="handleNavigateFile"
      @toc-headings="setTocHeadings" @scroll-to-heading="scrollToHeading"
      @toggle-wrap="entryDetailStore.toggleWrap()"
      @close-file-drawer="showFileDrawer = false" @close-toc-drawer="showTocDrawer = false"
      @select-visibility="handleVisibilitySelect" @remove-from-team="handleRemoveFromTeam"
      @select-line-range="handleSelectLineRange"
    />

    <EntryDetailMobileBar
      :is-multi-file="entryDetailStore.isMultiFile" :is-markdown="isMarkdown"
      :toc-headings="tocHeadings" :is-binary="isBinary"
      :can-wrap="entryDetailStore.canWrap" :can-copy="entryDetailStore.canCopy"
      :can-add-files="canAddFiles" :wrap-enabled="entryDetailStore.wrapEnabled"
      :show-file-drawer="showFileDrawer" :show-toc-drawer="showTocDrawer"
      :overflow-items="overflowItems" :current-entry="currentEntry"
      :source-view-mode="sourceViewMode" :is-rich-renderable="isRichRenderable"
      :auth-state="authState" :active-file="activeFile" :slug="slug"
      :show-threads-button="showThreadsButton" :show-share-button="showShareButton" :share-dialog-open="shareDialogOpen"
      :active-share-count="activeShareCount"
      @toggle-file-drawer="showFileDrawer = !showFileDrawer"
      @toggle-toc-drawer="toggleTocDrawer" @toggle-source-view="sourceViewMode = !sourceViewMode"
      @toggle-wrap="entryDetailStore.toggleWrap()" @copy-content="copyContent"
      @open-add-files="showAddFilesDialog = true"
      @open-login="showLogin = true" @star-changed="handleStarChanged"
      @fullscreen="handleFullscreen" @toggle-threads="showThreads = !showThreads" @toggle-share-dialog="shareDialogOpen = $event"
    />

    <EntryDetailDialogs
      :show-confirm-delete="actions.showConfirmDelete.value" :delete-message="deleteMessage"
      :show-expires-in-dialog="actions.showExpiresInDialog.value" :show-login="showLogin"
      :show-add-files-dialog="showAddFilesDialog"
      :existing-paths="currentEntry?.files.map(f => f.path ?? f.filename) ?? []" :entry-files="currentEntry?.files ?? []"
      :is-share-access="isShareAccess" :slug="slug"
      :is-archived="currentEntry?.status === 'archived'"
      :shared-by="currentEntry?.shareContext?.sharedBy ?? null"
      :show-origin-audit="showOriginAuditDialog" :origin="currentEntry?.origin"
      :initial-audit-events="currentEntry?.auditEvents"
      :show-revision-history="showRevisionHistory" :show-publish-revision="showPublishRevision" :show-threads="showThreads"
      :active-file-path="activeFile?.path ?? activeFile?.filename ?? null" :active-file-id="activeFile?.id ?? null" :is-mobile="isMobile"
      :entry-uid="currentEntry?.entry_uid ?? null" :head-version="currentEntry?.head_version ?? 0"
      :resolved-version="currentEntry?.resolved_version ?? null" :audience-generation="currentEntry?.audience_generation ?? 1"
      :can-publish-revision="canAddFiles" :is-public="isPublicEntry" :team-count="currentEntry?.teams?.length ?? 0"
      :composer-preset="composerPreset"
      @update:show-confirm-delete="actions.showConfirmDelete.value = $event"
      @confirm-delete="actions.handleDelete(router)" @cancel-delete="actions.cancelDelete()"
      @update:show-expires-in-dialog="actions.showExpiresInDialog.value = $event"
      @expires-in-updated="actions.handleExpiresInUpdated(slug)"
      @update:show-add-files-dialog="showAddFilesDialog = $event"
      @files-uploaded="handleFilesUploaded"
      @update:show-login="showLogin = $event" @update:show-origin-audit="showOriginAuditDialog = $event"
      @update:show-revision-history="showRevisionHistory = $event" @update:show-publish-revision="showPublishRevision = $event"
      @update:show-threads="showThreads = $event" @select-version="handleSelectVersion" @revision-published="handleRevisionPublished"
      @focus-thread="handleFocusThread"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, nextTick, provide } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { storeToRefs } from 'pinia'
import { useEntryDetailStore } from '@/stores/entryDetail'
import { useAuthStore } from '@/stores/auth'
import { useShareStore } from '@/stores/share'
import { useTeamStore } from '@/stores/team'
import { isExpired } from '@/utils/expires'
import { useEntryDetailUrlSync, useTocAutoExpand, useRouteDrivenLoad } from '@/composables/useEntryDetailUrlSync'
import { useZenMode } from '@/composables/useZenMode'
import { useResponsiveLayout } from '@/composables/useResponsiveLayout'
import { useEntryDetailComputed } from '@/composables/useEntryDetailComputed'
import { useEntryDetailActions } from '@/composables/useEntryDetailActions'
import { useEntryThreadFocus } from '@/composables/useEntryThreadFocus'
import { useToast } from '@/composables/useToast'
import { ZenModeKey, IsMobileKey, ZenAriaTextKey } from '@/composables/entryDetailKeys'
import EntryDetailHeader from '@/components/EntryDetailHeader.vue'
import EntryDetailBanners from '@/components/EntryDetailBanners.vue'
import EntryDetailContent from '@/components/EntryDetailContent.vue'
import EntryDetailMobileBar from '@/components/EntryDetailMobileBar.vue'
import EntryDetailDialogs from '@/components/EntryDetailDialogs.vue'
import type { Entry, ShareInfo } from '@/types'

const props = defineProps<{ slug: string }>()
const router = useRouter()
const route = useRoute()
const entryDetailStore = useEntryDetailStore()
const slug = computed(() => entryDetailStore.currentEntry?.slug || props.slug)
const authStore = useAuthStore()
const shareStore = useShareStore()
const teamStore = useTeamStore()
const toast = useToast()
const { currentEntry, activeFile, fileContent } = storeToRefs(entryDetailStore)
const { authState } = storeToRefs(authStore)
const { teamsLoaded: rawTeamsLoaded, owned: rawTeamOwned, joined: rawTeamJoined, error: rawTeamError } = storeToRefs(teamStore)

const { zenMode, zenAriaText, handleZenKeydown } = useZenMode(() => route.meta?.zen === 'locked')
const { isMobile, isDesktop, handleResize } = useResponsiveLayout()
provide(ZenModeKey, zenMode); provide(IsMobileKey, isMobile); provide(ZenAriaTextKey, zenAriaText)

const {
  isMarkdown, isHtml, isCsv, isTsv, isJson, isYaml, isXml, isSvg, isRichRenderable,
  isImage, isBinary, pathMap, siblingFileIds,
  entryTitle, tocHeadings, setTocHeadings, copyContent, downloadFile, downloadPack,
  scrollToHeading, handleNavigateFile,
} = useEntryDetailComputed(slug, currentEntry, activeFile)

const showLogin = ref(false), showFileDrawer = ref(false), showTocDrawer = ref(false)
const showOriginAuditDialog = ref(false), showAddFilesDialog = ref(false)
const showRevisionHistory = ref(false), showPublishRevision = ref(false), showThreads = ref(false)
const shareDialogOpen = ref(false), shareErrorState = ref(false)
const isFileTreeOpen = ref(false), isTocOpen = ref(false), sourceViewMode = ref(false)

const showOriginAudit = computed(() => Boolean(currentEntry.value && currentEntry.value.origin !== undefined))
const actions = useEntryDetailActions(currentEntry, activeFile, downloadFile, downloadPack, {
  showOriginAudit, onOpenOriginAudit: () => { showOriginAuditDialog.value = true },
})
const { deleteMessage, overflowItems, visibilityDisabled, handleVisibilitySelect, handleRemoveFromTeam } = actions

watch(() => entryDetailStore.activeFile?.id, () => { sourceViewMode.value = false })
const isShareExpired = (share: ShareInfo): boolean => (share.expiresAt ? new Date(share.expiresAt) <= new Date() : false)
const isOwner = computed(() => currentEntry.value ? authStore.isOwner(currentEntry.value.ownerId) : false)
const isPublicEntry = computed(() => Boolean(currentEntry.value?.isPublic))
const isExpiredButActive = computed(() => currentEntry.value ? isExpired(currentEntry.value) : false)
// contract: G12-C2
const canAddFiles = computed(() => Boolean(isOwner.value && currentEntry.value && currentEntry.value.status === 'active' && !isExpiredButActive.value))
const isShareAccess = computed(() => Boolean(currentEntry.value && !authStore.isOwner(currentEntry.value.ownerId) && currentEntry.value.shareContext?.isShareAccess === true))
const showShareButton = computed(() => Boolean(currentEntry.value && currentEntry.value.status !== 'archived'))
const showThreadsButton = computed(() => Boolean(currentEntry.value && !isShareAccess.value && (currentEntry.value.head_version ?? 0) > 0))
const canManageShareLinks = computed(() => Boolean(currentEntry.value && isOwner.value && currentEntry.value.status !== 'archived' && !currentEntry.value.isPublic))
const activeShareCount = computed(() => canManageShareLinks.value ? shareStore.shares.filter(s => s.revokedAt === null && !isShareExpired(s)).length : 0)

const currentVersionNumber = computed(() => currentEntry.value?.resolved_version ?? currentEntry.value?.head_version ?? null)
const isHistoricalEntry = computed(() => Boolean(currentEntry.value?.is_historical))
const activeShareToken = computed(() => typeof route.query.share === 'string' && route.query.share ? route.query.share : null)
provide('recteon:share-context', {
  canManageLinks: canManageShareLinks, isPublic: isPublicEntry, isExpired: isExpiredButActive,
  currentVersion: currentVersionNumber, isHistorical: isHistoricalEntry,
})

function handleSelectVersion(v: number): void {
  const s = currentEntry.value?.slug || props.slug
  if (s) router.push(currentEntry.value?.head_version === v ? { path: `/${s}` } : { path: `/${s}`, query: { v: String(v) } })
}

const {
  composerPreset, activeHighlightedLines, activeHighlightedRect,
  handleSelectLineRange, handleFocusThread, clearFocus,
} = useEntryThreadFocus({
  currentEntry, activeFile, currentVersion: currentVersionNumber, isRichRenderable,
  sourceViewMode, showThreads, selectFile: entryDetailStore.selectFile, selectVersion: handleSelectVersion,
})

const allTeams = computed(() => [...(rawTeamOwned?.value ?? []), ...(rawTeamJoined?.value ?? [])])
const ownedTeamSlugs = computed(() => (rawTeamOwned?.value ?? []).map(t => t.slug))
const teamsFailed = computed(() => (rawTeamError?.value ?? null) !== null)
const teamsLoaded = computed(() => rawTeamsLoaded?.value ?? false)
function ensureMyTeamsLoaded(): void {
  if (authState?.value === 'authenticated' && !teamsLoaded.value) teamStore.loadMyTeams()
}
if (authState) watch(authState, (state) => { if (state === 'authenticated') ensureMyTeamsLoaded() })

function handleStarChanged(data: { starCount: number; isStarred: boolean }): void { entryDetailStore.syncStar(data) }
async function handleFilesUploaded(payload: { entry: Entry; addedPaths: string[] }): Promise<void> {
  await entryDetailStore.applyUpdatedEntry(payload.entry, payload.addedPaths[0])
  if (isDesktop.value && entryDetailStore.isMultiFile) isFileTreeOpen.value = true
  toast.show(payload.addedPaths.length > 0 ? `已添加 ${payload.addedPaths.length} 个文件` : '文件已更新', 'success')
}
const handleViewLatestVersion = (): void => { const s = currentEntry.value?.slug || props.slug; if (s) router.push({ path: `/${s}` }) }
async function handleRevisionPublished(): Promise<void> {
  const s = currentEntry.value?.slug || props.slug
  if (s) await router.push({ path: `/${s}` })
  await loadFromRoute(s); toast.show('新版本已发布', 'success')
}

const { suppressUrlSync, syncUrl, handleFullscreen } = useEntryDetailUrlSync(slug, route, router, currentEntry, activeFile)
const { toggleToc, toggleTocDrawer, resetUserToggledToc } = useTocAutoExpand(tocHeadings, isMarkdown, isDesktop, isTocOpen, showTocDrawer)
const { loadFromRoute } = useRouteDrivenLoad(route, entryDetailStore, currentEntry, suppressUrlSync, syncUrl, shareErrorState, nextTick)

onMounted(async () => {
  await loadFromRoute(props.slug)
  document.addEventListener('keydown', handleZenKeydown); window.addEventListener('resize', handleResize)
  ensureMyTeamsLoaded()
  if (isDesktop.value && entryDetailStore.isMultiFile) isFileTreeOpen.value = true
})
onUnmounted(() => { document.removeEventListener('keydown', handleZenKeydown); window.removeEventListener('resize', handleResize) })

watch(
  () => [props.slug, route.query.file, route.query.share, route.query.v, route.params.entryUid, route.params.version] as const,
  async ([newSlug], old) => {
    if (!old || old[0] !== newSlug) {
      isFileTreeOpen.value = false; isTocOpen.value = false
      showOriginAuditDialog.value = false; showAddFilesDialog.value = false
      showRevisionHistory.value = false; showPublishRevision.value = false; showThreads.value = false
      clearFocus(); resetUserToggledToc()
    }
    await loadFromRoute(newSlug)
  },
)
watch(
  () => [route.query?.action, currentEntry.value?.slug, authState?.value, canAddFiles.value] as const,
  async ([action, entrySlug, state, allowed]) => {
    if (action !== 'upload' || !entrySlug || entrySlug !== props.slug || state === 'loading' || !allowed) return
    showAddFilesDialog.value = true
    const nextQuery = { ...route.query }; delete nextQuery.action
    await router.replace({ query: nextQuery })
  },
  { immediate: true },
)
watch(() => [canManageShareLinks.value, slug.value] as const, ([canManage, s]) => { if (canManage && s) shareStore.fetchShares(s) }, { immediate: true })
watch(() => entryDetailStore.currentEntry, (entry) => {
  document.querySelectorAll('link[data-recteon-raw]').forEach(el => el.remove())
  if (entry) {
    const link = document.createElement('link')
    link.rel = 'alternate'; link.type = 'application/json'; link.href = `/api/v1/entries/${entry.slug}/raw`
    link.setAttribute('data-recteon-raw', '1'); document.head.appendChild(link)
  }
  if (isDesktop.value && entryDetailStore.isMultiFile) isFileTreeOpen.value = true
}, { immediate: true })
</script>

<style scoped>
.entry-detail { display: flex; flex-direction: column; min-height: 100vh; background: var(--c-bg); }
.entry-detail.zen-mode :deep(.detail-header), .entry-detail.zen-mode :deep(.mobile-sticky-header),
.entry-detail.zen-mode :deep(.mobile-bottom-bar), .entry-detail.zen-mode :deep(.meta-tags-bar) { display: none; }
@media (max-width: 640px) { .entry-detail.zen-mode :deep(.content-area) { padding-bottom: var(--space-3); } }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border-width: 0; }
</style>
