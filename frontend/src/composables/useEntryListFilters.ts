// contract: G11-C5
import { computed, nextTick, ref, watch, type ComputedRef, type Ref } from 'vue'
import type { Router } from 'vue-router'
import { useDebounce } from '@/composables/useDebounce'
import { mergeQuery } from '@/views/searchUrl.logic'
import type { AuthState } from '@/types'

export type ActiveView = 'all' | 'teams'
export type TabKey = 'all' | 'mine' | 'teams' | 'archived' | 'starred'
export type OriginFilterKey =
  | 'created_by_agent'
  | 'client_type'
  | 'auth_type'
  | 'created_by_credential_id'

export interface TabDef {
  key: TabKey
  label: string
  testid: string
}

export const ENTRY_LIST_TAB_DEFS: TabDef[] = [
  { key: 'all', label: 'All', testid: 'tab-all' },
  { key: 'mine', label: 'Mine', testid: 'tab-mine' },
  { key: 'teams', label: 'Teams', testid: 'tab-teams' },
  { key: 'archived', label: 'Archived', testid: 'tab-archived' },
  { key: 'starred', label: 'Starred', testid: 'tab-starred' },
]

export interface UseEntryListFiltersOptions {
  router: Router
  getOwner: () => string | undefined
  authState: Ref<AuthState>
  perPage: Ref<number>
  teamsLoaded: ComputedRef<boolean>
  isTeamMember: (slug: string) => boolean
  ensureMyTeamsLoaded: () => void
  loadEntries: (params: Record<string, unknown>, opts?: Record<string, unknown>) => unknown
}

export function useEntryListFilters(options: UseEntryListFiltersOptions) {
  const {
    router,
    getOwner,
    authState,
    perPage,
    teamsLoaded,
    isTeamMember,
    ensureMyTeamsLoaded,
    loadEntries,
  } = options

  const currentOwner = ref<string | null>(null)
  const currentStatus = ref<string | null>(null)
  const currentStarred = ref(false)
  const currentTags = ref<string[]>([])
  const currentTeam = ref<string | null>(null)
  const currentCreatedByAgent = ref<string | null>(null)
  const originAgentInput = ref('')
  const currentClientType = ref('')
  const currentAuthType = ref('')
  const currentCredentialId = ref<string | null>(null)
  const activeView = ref<ActiveView>('all')
  const unavailableTeam = ref<string | null>(null)
  const searchQuery = ref('')
  const currentPage = ref(1)

  let suppressRouteUpdate = false
  let teamRestorePending = false

  const hasOriginFilter = computed(() =>
    !!(
      currentCreatedByAgent.value
      || currentClientType.value
      || currentAuthType.value
      || currentCredentialId.value
    ),
  )

  function buildOriginParams() {
    if (authState.value !== 'authenticated') return {}
    const parsedCredId = currentCredentialId.value ? Number(currentCredentialId.value) : NaN
    return {
      createdByAgent: currentCreatedByAgent.value || undefined,
      clientType: currentClientType.value || undefined,
      authType: currentAuthType.value || undefined,
      createdByCredentialId:
        Number.isInteger(parsedCredId) && parsedCredId > 0 ? parsedCredId : undefined,
    }
  }

  const effectiveOwner = computed(() => getOwner() || currentOwner.value || undefined)
  const effectiveStatus = computed(() => currentStatus.value || undefined)
  const effectiveStarred = computed(() => (currentStarred.value ? true : undefined))
  const effectiveTeam = computed(() => {
    if (currentTeam.value) return currentTeam.value
    if (activeView.value === 'teams') return 'me'
    return undefined
  })

  function isTabActive(key: TabKey): boolean {
    if (key === 'all') {
      return (
        !currentOwner.value
        && !currentStatus.value
        && !currentStarred.value
        && !currentTeam.value
        && activeView.value !== 'teams'
      )
    }
    if (key === 'mine') {
      return (
        currentOwner.value === 'me'
        && !currentStarred.value
        && !currentTeam.value
        && activeView.value !== 'teams'
      )
    }
    if (key === 'teams') {
      return activeView.value === 'teams'
    }
    if (key === 'archived') {
      return (
        currentStatus.value === 'archived'
        && !currentStarred.value
        && !currentTeam.value
        && activeView.value !== 'teams'
      )
    }
    return !!currentStarred.value && activeView.value !== 'teams'
  }

  function updateURL(params: Record<string, string | undefined>): void {
    const currentQuery = window.location.search.slice(1)
    const newQuery = mergeQuery(currentQuery, params)
    const owner = getOwner()
    const path = owner ? `/users/${owner}` : '/explore'

    suppressRouteUpdate = true
    if (!newQuery) {
      router.push({ path })
    } else {
      const queryObj: Record<string, string> = {}
      new URLSearchParams(newQuery).forEach((value, key) => {
        queryObj[key] = value
      })
      router.push({ path, query: queryObj })
    }
    nextTick(() => {
      suppressRouteUpdate = false
    })
  }

  function loadCurrent(page = currentPage.value, opts?: Record<string, unknown>) {
    const params = {
      page,
      perPage: perPage.value,
      owner: effectiveOwner.value,
      status: effectiveStatus.value,
      starred: effectiveStarred.value,
      team: effectiveTeam.value,
      q: searchQuery.value || undefined,
      tags: currentTags.value.length ? currentTags.value : undefined,
      ...buildOriginParams(),
    }
    if (opts !== undefined) {
      loadEntries(params, opts)
    } else {
      loadEntries(params)
    }
  }

  function loadNow() {
    currentPage.value = 1
    loadCurrent(1)
  }

  function flushSearch() {
    const q = searchQuery.value.trim()
    updateURL({ q: q || undefined, page: undefined })
    currentPage.value = 1
    loadEntries({
      page: 1,
      perPage: perPage.value,
      owner: effectiveOwner.value,
      status: effectiveStatus.value,
      starred: effectiveStarred.value,
      team: effectiveTeam.value,
      q: q || undefined,
      tags: currentTags.value.length ? currentTags.value : undefined,
      ...buildOriginParams(),
    })
  }

  function clearSearch() {
    searchQuery.value = ''
    updateURL({ q: undefined })
    currentPage.value = 1
    loadEntries({
      page: 1,
      perPage: perPage.value,
      owner: effectiveOwner.value,
      status: effectiveStatus.value,
      starred: effectiveStarred.value,
      team: effectiveTeam.value,
      tags: currentTags.value.length ? currentTags.value : undefined,
      ...buildOriginParams(),
    })
  }

  const debouncedSearch = useDebounce(flushSearch, 300)

  function onSearchKeydown(e: KeyboardEvent) {
    if (e.key === 'Enter') {
      flushSearch()
    } else if (e.key === 'Escape') {
      clearSearch()
    }
  }

  watch(
    () => searchQuery.value,
    () => {
      debouncedSearch()
    },
  )

  function applyOriginFilters() {
    const trimmedAgent = originAgentInput.value.trim()
    currentCreatedByAgent.value = trimmedAgent || null
    updateURL({
      created_by_agent: currentCreatedByAgent.value || undefined,
      client_type: currentClientType.value || undefined,
      auth_type: currentAuthType.value || undefined,
      created_by_credential_id: currentCredentialId.value || undefined,
      page: undefined,
    })
    loadNow()
  }

  function clearOriginFilter(key: OriginFilterKey) {
    if (key === 'created_by_agent') {
      currentCreatedByAgent.value = null
      originAgentInput.value = ''
    } else if (key === 'client_type') {
      currentClientType.value = ''
    } else if (key === 'auth_type') {
      currentAuthType.value = ''
    } else if (key === 'created_by_credential_id') {
      currentCredentialId.value = null
    }
    updateURL({ [key]: undefined, page: undefined })
    loadNow()
  }

  function selectTab(key: TabKey) {
    if (key === 'all') {
      currentOwner.value = null
      currentStatus.value = null
      currentStarred.value = false
      currentTeam.value = null
      activeView.value = 'all'
      loadNow()
      updateURL({
        owner: undefined,
        status: undefined,
        starred: undefined,
        view: undefined,
        team: undefined,
        page: undefined,
      })
    } else if (key === 'mine') {
      currentOwner.value = 'me'
      currentStatus.value = null
      currentStarred.value = false
      currentTeam.value = null
      activeView.value = 'all'
      loadNow()
      updateURL({
        owner: 'me',
        status: undefined,
        starred: undefined,
        view: undefined,
        team: undefined,
        page: undefined,
      })
    } else if (key === 'archived') {
      currentOwner.value = null
      currentStatus.value = 'archived'
      currentStarred.value = false
      currentTeam.value = null
      activeView.value = 'all'
      loadNow()
      updateURL({
        owner: undefined,
        status: 'archived',
        starred: undefined,
        view: undefined,
        team: undefined,
        page: undefined,
      })
    } else if (key === 'starred') {
      currentOwner.value = null
      currentStatus.value = null
      currentStarred.value = true
      currentTeam.value = null
      currentTags.value = []
      activeView.value = 'all'
      loadNow()
      updateURL({
        owner: undefined,
        status: undefined,
        starred: '1',
        view: undefined,
        team: undefined,
        page: undefined,
      })
    } else if (key === 'teams') {
      currentOwner.value = null
      currentStatus.value = null
      currentStarred.value = false
      currentTeam.value = null
      activeView.value = 'teams'
      ensureMyTeamsLoaded()
      loadNow()
      updateURL({
        owner: undefined,
        status: undefined,
        starred: undefined,
        view: 'teams',
        team: undefined,
        page: undefined,
      })
    }
  }

  function selectTeamChip(slug: string) {
    currentTeam.value = slug
    activeView.value = 'teams'
    currentOwner.value = null
    currentStatus.value = null
    currentStarred.value = false
    loadNow()
    updateURL({
      view: 'teams',
      team: slug,
      owner: undefined,
      status: undefined,
      starred: undefined,
      page: undefined,
    })
  }

  function clearTeamFilter() {
    currentTeam.value = null
    activeView.value = 'teams'
    unavailableTeam.value = null
    currentPage.value = 1
    loadEntries({
      page: 1,
      perPage: perPage.value,
      team: 'me',
      owner: undefined,
      status: undefined,
      starred: undefined,
      q: searchQuery.value || undefined,
      tags: currentTags.value.length ? currentTags.value : undefined,
      ...buildOriginParams(),
    })
    updateURL({
      team: undefined,
      view: 'teams',
      owner: undefined,
      status: undefined,
      starred: undefined,
      page: undefined,
    })
  }

  function clearOwnerFilter() {
    currentOwner.value = null
    currentStatus.value = null
    currentStarred.value = false
    currentTeam.value = null
    activeView.value = 'all'
    currentPage.value = 1
    loadEntries({
      page: 1,
      perPage: perPage.value,
      starred: undefined,
      team: undefined,
      q: searchQuery.value || undefined,
      tags: currentTags.value.length ? currentTags.value : undefined,
      ...buildOriginParams(),
    })
    updateURL({
      owner: undefined,
      status: undefined,
      starred: undefined,
      view: undefined,
      team: undefined,
      page: undefined,
    })
  }

  function removeTag(tag: string) {
    currentTags.value = currentTags.value.filter((t) => t !== tag)
    currentPage.value = 1
    updateURL({
      tags: currentTags.value.length ? currentTags.value.join(',') : undefined,
      page: undefined,
    })
    loadCurrent(1)
  }

  function onTablistKeydown(e: KeyboardEvent) {
    const tabs = Array.from(document.querySelectorAll<HTMLButtonElement>('.owner-tab'))
    const currentIndex = tabs.indexOf(document.activeElement as HTMLButtonElement)
    if (e.key === 'ArrowRight' && currentIndex >= 0 && tabs[currentIndex + 1]) {
      e.preventDefault()
      tabs[currentIndex + 1].focus()
      selectTab(ENTRY_LIST_TAB_DEFS[currentIndex + 1].key)
    } else if (e.key === 'ArrowLeft' && currentIndex > 0) {
      e.preventDefault()
      tabs[currentIndex - 1].focus()
      selectTab(ENTRY_LIST_TAB_DEFS[currentIndex - 1].key)
    } else if (e.key === 'Home' && tabs.length) {
      e.preventDefault()
      tabs[0].focus()
      selectTab(ENTRY_LIST_TAB_DEFS[0].key)
    } else if (e.key === 'End' && tabs.length) {
      e.preventDefault()
      tabs[tabs.length - 1].focus()
      selectTab(ENTRY_LIST_TAB_DEFS[tabs.length - 1].key)
    }
  }

  function resetOriginFilters() {
    currentCreatedByAgent.value = null
    originAgentInput.value = ''
    currentClientType.value = ''
    currentAuthType.value = ''
    currentCredentialId.value = null
  }

  function applyUrlToState() {
    const urlParams = new URLSearchParams(window.location.search)
    const authenticated = authState.value === 'authenticated'

    searchQuery.value = urlParams.get('q') ?? ''
    const pageParam = urlParams.get('page')
    currentPage.value = pageParam && parseInt(pageParam, 10) > 0 ? parseInt(pageParam, 10) : 1
    const tagsParam = urlParams.get('tags')
    currentTags.value = tagsParam ? tagsParam.split(',').filter(Boolean) : []

    if (authenticated) {
      currentCreatedByAgent.value = urlParams.get('created_by_agent') || null
      originAgentInput.value = currentCreatedByAgent.value ?? ''
      currentClientType.value = urlParams.get('client_type') ?? ''
      currentAuthType.value = urlParams.get('auth_type') ?? ''
      currentCredentialId.value = urlParams.get('created_by_credential_id') || null
    } else {
      resetOriginFilters()
    }

    if (getOwner()) {
      currentOwner.value = null
      currentStatus.value = null
      currentStarred.value = false
      currentTeam.value = null
      activeView.value = 'all'
      return
    }

    const starredParam = urlParams.get('starred')
    const ownerParam = urlParams.get('owner')
    const statusParam = urlParams.get('status')
    const viewParam = urlParams.get('view')
    const teamParam = urlParams.get('team')

    currentStarred.value = starredParam === '1' && authenticated
    if (currentStarred.value) {
      currentOwner.value = null
      currentStatus.value = null
      currentTeam.value = null
      activeView.value = 'all'
      return
    }

    // owner/status/archived dims (mutually exclusive with team/view)
    currentOwner.value = null
    currentStatus.value = null
    currentTeam.value = null
    unavailableTeam.value = null
    activeView.value = 'all'

    if (ownerParam === 'me' && authenticated) {
      currentOwner.value = 'me'
    } else if (ownerParam && ownerParam !== 'me') {
      currentOwner.value = ownerParam
    }
    if (statusParam) {
      currentStatus.value = statusParam
    }

    if (authenticated && viewParam === 'teams') {
      activeView.value = 'teams'
    }

    if (authenticated && teamParam) {
      if (teamsLoaded.value) {
        if (isTeamMember(teamParam)) {
          currentTeam.value = teamParam
          activeView.value = 'teams'
        } else {
          unavailableTeam.value = teamParam
        }
      } else {
        teamRestorePending = true
      }
    }
  }

  watch(teamsLoaded, (loaded) => {
    if (loaded && teamRestorePending) {
      teamRestorePending = false
      const teamParam = new URLSearchParams(window.location.search).get('team')
      if (teamParam) {
        if (isTeamMember(teamParam)) {
          currentTeam.value = teamParam
          activeView.value = 'teams'
        } else {
          unavailableTeam.value = teamParam
        }
      }
    }
  })

  watch(currentPage, (newPage) => {
    updateURL({
      page: newPage > 1 ? String(newPage) : undefined,
      starred: effectiveStarred.value ? '1' : undefined,
      team: currentTeam.value || undefined,
      view: activeView.value === 'teams' ? 'teams' : undefined,
    })
    loadCurrent(newPage)
  })

  function isRouteUpdateSuppressed(): boolean {
    return suppressRouteUpdate
  }

  return {
    tabDefs: ENTRY_LIST_TAB_DEFS,
    currentOwner,
    currentStatus,
    currentStarred,
    currentTags,
    currentTeam,
    currentCreatedByAgent,
    originAgentInput,
    currentClientType,
    currentAuthType,
    currentCredentialId,
    activeView,
    unavailableTeam,
    searchQuery,
    currentPage,
    hasOriginFilter,
    effectiveOwner,
    effectiveStatus,
    effectiveStarred,
    effectiveTeam,
    buildOriginParams,
    isTabActive,
    updateURL,
    loadCurrent,
    loadNow,
    flushSearch,
    clearSearch,
    onSearchKeydown,
    applyOriginFilters,
    clearOriginFilter,
    selectTab,
    selectTeamChip,
    clearTeamFilter,
    clearOwnerFilter,
    removeTag,
    onTablistKeydown,
    resetOriginFilters,
    applyUrlToState,
    isRouteUpdateSuppressed,
  }
}
