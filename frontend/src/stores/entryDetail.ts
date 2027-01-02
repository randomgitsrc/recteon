import { ref, computed } from 'vue'
import { defineStore } from 'pinia'
import { api } from '@/api/client'
import { createLoadGuard, resolveLoadTarget } from '@/composables/useLoadGuard'
import type { Entry, File, TeamRef } from '@/types'

export const useEntryDetailStore = defineStore('entryDetail', () => {
  const currentEntry = ref<Entry | null>(null)
  const activeFile = ref<File | null>(null)
  const fileContent = ref<string>('')
  const wrapEnabled = ref(false)
  const loading = ref(false)
  const error = ref<string | null>(null)
  const activeShareToken = ref<string | null>(null)
  const loadGuard = createLoadGuard()

  function fetchContent(slug: string, fileId: number, entry: Entry | null, explicitVersion?: number, explicitShare?: string) {
    const v = explicitVersion ?? (entry?.is_historical ? entry.resolved_version : undefined)
    const s = explicitShare ?? activeShareToken.value ?? undefined
    return (v != null || s) ? api.getFileContent(slug, fileId, { version: v ?? undefined, shareToken: s }) : api.getFileContent(slug, fileId)
  }

  const isMultiFile = computed(() => (currentEntry.value?.files.length ?? 0) > 1)
  const canWrap = computed(() => {
    if (!activeFile.value || activeFile.value.isBinary) return false
    return activeFile.value.language !== 'markdown' && activeFile.value.language !== 'html'
  })
  const canCopy = computed(() => Boolean(activeFile.value && !activeFile.value.isBinary))
  const canDownload = computed(() => activeFile.value !== null)
  const canPack = computed(() => (currentEntry.value?.files.length ?? 0) > 1)

  async function loadEntry(slug: string, fileId?: number, shareToken?: string, version?: number): Promise<void> {
    const seq = loadGuard.next()
    const isStale = () => !loadGuard.isCurrent(seq)
    activeShareToken.value = shareToken ?? null
    loading.value = true
    error.value = null
    try {
      const [entry, prefetched] = await Promise.all([
        api.getEntry(slug, version != null ? { shareToken, version } : shareToken),
        (!shareToken && version == null && fileId != null && fileId > 0) ? api.getFileContent(slug, fileId).catch(() => null) : Promise.resolve(null),
      ])
      if (isStale()) return
      const { targetFile, content, needFetchTarget } = resolveLoadTarget(entry, fileId, prefetched)
      currentEntry.value = entry
      activeFile.value = targetFile
      fileContent.value = content ?? ''
      if (targetFile && needFetchTarget) {
        const body = await fetchContent(slug, targetFile.id, entry, version, shareToken)
        if (!isStale()) fileContent.value = body
      }
    } catch (err: any) {
      if (isStale()) return
      error.value = shareToken
        ? 'This share link is no longer valid.'
        : (err instanceof Error ? err.message : 'Failed to load entry')
      currentEntry.value = null
    } finally {
      if (!isStale()) loading.value = false
    }
  }

  async function loadPinnedRevision(entryUid: string, version: number, fileId?: number, shareToken?: string): Promise<void> {
    const seq = loadGuard.next()
    const isStale = () => !loadGuard.isCurrent(seq)
    activeShareToken.value = shareToken ?? null
    loading.value = true; error.value = null
    try {
      const entry = await api.resolvePinnedRevision(entryUid, version, shareToken ? { shareToken } : undefined)
      if (isStale()) return
      const { targetFile, content, needFetchTarget } = resolveLoadTarget(entry, fileId, null)
      currentEntry.value = entry; activeFile.value = targetFile; fileContent.value = content ?? ''
      if (targetFile && needFetchTarget) {
        const body = await fetchContent(entry.slug, targetFile.id, entry, version, shareToken)
        if (!isStale()) fileContent.value = body
      }
    } catch (err: any) {
      if (isStale()) return
      error.value = err instanceof Error ? err.message : 'Failed to load pinned revision'
      currentEntry.value = null
    } finally { if (!isStale()) loading.value = false }
  }

  async function selectFile(file: File): Promise<void> {
    if (activeFile.value?.id === file.id) return
    const seq = loadGuard.next()
    activeFile.value = file
    fileContent.value = ''
    if (file.isBinary || !currentEntry.value) return
    try {
      const content = await fetchContent(currentEntry.value.slug, file.id, currentEntry.value)
      if (loadGuard.isCurrent(seq)) fileContent.value = content
    } catch (err) {
      if (loadGuard.isCurrent(seq)) error.value = err instanceof Error ? err.message : 'Failed to load file content'
    }
  }

  // contract: G12-C2
  async function applyUpdatedEntry(updatedEntry: Entry, selectFirstNewPath?: string): Promise<void> {
    const seq = loadGuard.next()
    currentEntry.value = updatedEntry
    error.value = null
    const targetFile =
      (selectFirstNewPath ? updatedEntry.files.find(f => (f.path ?? f.filename) === selectFirstNewPath) : undefined) ??
      (activeFile.value ? updatedEntry.files.find(f => f.id === activeFile.value!.id) : undefined) ??
      updatedEntry.files[updatedEntry.files.length - 1] ?? null
    const changed = activeFile.value?.id !== targetFile?.id
    activeFile.value = targetFile
    if (!targetFile || targetFile.isBinary) { fileContent.value = ''; return }
    if (!changed && fileContent.value) return
    fileContent.value = ''
    try {
      const content = await fetchContent(updatedEntry.slug, targetFile.id, updatedEntry)
      if (loadGuard.isCurrent(seq)) fileContent.value = content
    } catch (err) {
      if (loadGuard.isCurrent(seq)) error.value = err instanceof Error ? err.message : 'Failed to load file content'
    }
  }

  const toggleWrap = (): void => { wrapEnabled.value = !wrapEnabled.value }
  function clearEntry(): void {
    currentEntry.value = null; activeFile.value = null; fileContent.value = ''
    wrapEnabled.value = false; activeShareToken.value = null; error.value = null
  }
  function syncVisibility(
    slug: string,
    patch: { isPublic: boolean; teamId: number | null; team: TeamRef | null; teams?: TeamRef[] },
  ): void {
    if (currentEntry.value?.slug !== slug) return
    currentEntry.value = {
      ...currentEntry.value,
      isPublic: patch.isPublic, teamId: patch.teamId, team: patch.team,
      teams: patch.teams ?? (patch.team ? [patch.team] : []),
    }
  }
  function syncStar(data: { starCount: number; isStarred: boolean }): void {
    if (!currentEntry.value) return
    currentEntry.value = { ...currentEntry.value, starCount: data.starCount, isStarred: data.isStarred }
  }
  const clearIfSlug = (slug: string): void => { if (currentEntry.value?.slug === slug) clearEntry() }

  return {
    currentEntry, activeFile, fileContent, wrapEnabled, loading, error,
    isMultiFile, canWrap, canCopy, canDownload, canPack,
    loadEntry, loadPinnedRevision, selectFile, applyUpdatedEntry, toggleWrap, clearEntry, syncVisibility, syncStar, clearIfSlug,
  }
})
