import { ref } from 'vue'
import { defineStore } from 'pinia'
import { api } from '@/api/client'
import type { Entry, ListEntriesParams, TeamRef } from '@/types'
import { toPatchPayload } from '@/utils/visibility-target'
import type { VisibilityTarget } from '@/utils/visibility-options'
import { useEntryDetailStore } from './entryDetail'

let loadSeq = 0

export interface SetVisibilityResult { ok: boolean; revokedShares: number }

interface VisibilitySnapshot {
  isPublic: boolean
  teamId: number | null
  team: TeamRef | null
  teams: TeamRef[]
}

const toSnapshot = (entry: Entry): VisibilitySnapshot => ({
  isPublic: entry.isPublic,
  teamId: entry.teamId ?? null,
  team: entry.team ?? null,
  teams: entry.teams ? [...entry.teams] : (entry.team ? [entry.team] : []),
})

export const useEntryListStore = defineStore('entryList', () => {
  const entries = ref<Entry[]>([])
  const loading = ref(false)
  const error = ref<string | null>(null)
  const ownerFound = ref<boolean | null>(null)
  const page = ref(1)
  const perPage = ref(20)
  const total = ref(0)
  const inFlight = ref<Set<string>>(new Set())

  async function loadEntries(params?: ListEntriesParams, options?: { clearOnError?: boolean }): Promise<void> {
    const seq = ++loadSeq
    loading.value = true
    error.value = null
    try {
      const response = await api.listEntries(params)
      if (seq !== loadSeq) return
      entries.value = response.items
      page.value = response.page
      perPage.value = response.perPage
      total.value = response.total
      ownerFound.value = response.ownerFound ?? null
    } catch (err) {
      if (seq !== loadSeq) return
      const errObj = err as { code?: string; name?: string } | null
      if (errObj?.code === 'ERR_CANCELED' || errObj?.name === 'AbortError' || errObj?.name === 'CanceledError') return
      error.value = err instanceof Error ? err.message : 'Failed to load entries'
      if (options?.clearOnError !== false) entries.value = []
    } finally {
      if (seq === loadSeq) loading.value = false
    }
  }

  function applyPatch(entry: Entry, target: VisibilityTarget, updated?: Entry): void {
    if (updated) { Object.assign(entry, toSnapshot(updated)); return }
    if (target.kind === 'teams') {
      const nextTeams = target.teamSlugs.map((slug, idx) => ({ slug, name: target.teamNames[idx] ?? slug }))
      Object.assign(entry, { isPublic: false, teamId: null, team: nextTeams[0] ?? null, teams: nextTeams })
      return
    }
    if (target.kind === 'team') {
      const nextTeam = { slug: target.teamSlug, name: target.teamName }
      Object.assign(entry, { isPublic: false, teamId: null, team: nextTeam, teams: [nextTeam] })
      return
    }
    Object.assign(entry, { isPublic: target.kind === 'public', teamId: null, team: null, teams: [] })
  }

  async function setVisibility(entry: Entry, target: VisibilityTarget): Promise<SetVisibilityResult> {
    if (inFlight.value.has(entry.slug)) return { ok: false, revokedShares: 0 }
    inFlight.value.add(entry.slug)
    const snapshot = toSnapshot(entry)
    applyPatch(entry, target)
    try {
      const updated = await api.updateEntry(entry.slug, toPatchPayload(target))
      applyPatch(entry, target, updated)
      useEntryDetailStore().syncVisibility(entry.slug, toSnapshot(updated))
      return { ok: true, revokedShares: updated.revokedShares ?? 0 }
    } catch {
      Object.assign(entry, snapshot)
      return { ok: false, revokedShares: 0 }
    } finally {
      inFlight.value.delete(entry.slug)
    }
  }

  async function toggleVisibility(entry: Entry): Promise<boolean> {
    const target: VisibilityTarget = entry.isPublic ? { kind: 'private' } : { kind: 'public' }
    return (await setVisibility(entry, target)).ok
  }

  async function removeFromTeam(slug: string, teamSlug: string): Promise<{ ok: boolean; slug: string; removedTeam: string; remainingTeamCount: number } | null> {
    if (inFlight.value.has(slug)) return null
    inFlight.value.add(slug)
    try {
      const res = await api.removeEntryFromTeam(slug, teamSlug)
      const detailStore = useEntryDetailStore()
      const idx = entries.value.findIndex(e => e.slug === slug)
      const existing = idx >= 0 ? entries.value[idx] : (detailStore.currentEntry?.slug === slug ? detailStore.currentEntry : null)
      if (existing) {
        const nextTeams = (existing.teams ?? (existing.team ? [existing.team] : [])).filter(t => t.slug !== teamSlug)
        const patch: VisibilitySnapshot = {
          isPublic: existing.isPublic,
          teamId: res.remainingTeamCount === 0 ? null : (existing.teamId ?? null),
          team: nextTeams[0] ?? null,
          teams: nextTeams,
        }
        if (idx >= 0) entries.value[idx] = { ...entries.value[idx], ...patch }
        detailStore.syncVisibility(slug, patch)
      }
      return res
    } catch {
      return null
    } finally {
      inFlight.value.delete(slug)
    }
  }

  async function deleteEntry(slug: string): Promise<boolean> {
    try {
      await api.deleteEntry(slug)
      entries.value = entries.value.filter(e => e.slug !== slug)
      useEntryDetailStore().clearIfSlug(slug)
      return true
    } catch {
      return false
    }
  }

  return {
    entries, loading, error, ownerFound, page, perPage, total, inFlight,
    loadEntries, setVisibility, toggleVisibility, removeFromTeam, deleteEntry,
  }
})
