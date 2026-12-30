import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { computed, ref } from 'vue'
import { readFileSync } from 'fs'
import { resolve } from 'path'
import { mount } from '@vue/test-utils'
import type { Router } from 'vue-router'
import { useEntryListFilters } from '@/composables/useEntryListFilters'
import ExploreFilterPanel from '@/components/ExploreFilterPanel.vue'
import type { AuthState } from '@/types'

const mockGetOriginOptions = vi.fn()

vi.mock('@/api/client', () => ({
  api: {
    getOriginOptions: (...args: unknown[]) => mockGetOriginOptions(...args),
  },
}))

function createMockRouter(): Router {
  return {
    push: vi.fn(),
  } as unknown as Router
}

describe('G14 Explore: platform-neutral dynamic origin options', () => {
  it('contains no hardcoded AI brand client options in EntryListToolbar or ExploreFilterPanel', () => {
    const toolbarSrc = readFileSync(
      resolve(__dirname, '../components/EntryListToolbar.vue'),
      'utf-8',
    )
    const panelSrc = readFileSync(
      resolve(__dirname, '../components/ExploreFilterPanel.vue'),
      'utf-8',
    )
    for (const src of [toolbarSrc, panelSrc]) {
      expect(src).not.toContain('value="gemini"')
      expect(src).not.toContain('value="claude"')
      expect(src).not.toContain('value="chatgpt"')
    }
  })

  it('renders custom client_type (opencode) and Unknown / Legacy dynamically from API options', () => {
    const wrapper = mount(ExploreFilterPanel, {
      props: {
        originOptions: {
          clients: [
            { value: 'opencode', count: 4 },
            { value: 'web', count: 2 },
          ],
          agents: [{ value: 'ci-bot', count: 4 }],
          authTypes: [
            { value: 'api_key', count: 4 },
            { value: 'session', count: 2 },
          ],
          unknownClientCount: 3,
        },
        originAgentInput: '',
        currentClientType: '',
        currentAuthType: '',
        hasOriginFilter: false,
      },
    })

    const clientOptions = wrapper
      .find('[data-testid="origin-filter-client"]')
      .findAll('option')
      .map((o) => ({ value: o.element.getAttribute('value'), text: o.text() }))

    expect(clientOptions).toEqual([
      { value: '', text: 'All clients' },
      { value: 'opencode', text: 'opencode (4)' },
      { value: 'web', text: 'web (2)' },
      { value: '__unknown__', text: 'Unknown / Legacy (3)' },
    ])

    const authOptions = wrapper
      .find('[data-testid="origin-filter-auth"]')
      .findAll('option')
      .map((o) => ({ value: o.element.getAttribute('value'), text: o.text() }))

    expect(authOptions).toEqual([
      { value: '', text: 'All auth' },
      { value: 'api_key', text: 'API Key (4)' },
      { value: 'session', text: 'Session (2)' },
    ])
  })
})

describe('G14 Explore: unified state, debounce cancellation & URL sync', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    mockGetOriginOptions.mockReset()
    mockGetOriginOptions.mockResolvedValue({
      clients: [{ value: 'opencode', count: 2 }],
      agents: [{ value: 'agent-a', count: 2 }],
      authTypes: [{ value: 'api_key', count: 2 }],
      unknownClientCount: 1,
    })
    window.history.replaceState({}, '', '/explore')
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('pressing Enter cancels pending debounce so loadEntries fires only once', async () => {
    const loadEntries = vi.fn()
    const filters = useEntryListFilters({
      router: createMockRouter(),
      getOwner: () => undefined,
      authState: ref<AuthState>('authenticated'),
      perPage: ref(20),
      teamsLoaded: computed(() => true),
      isTeamMember: () => true,
      ensureMyTeamsLoaded: vi.fn(),
      loadEntries,
    })

    filters.searchQuery.value = '0.5.25'
    await Promise.resolve()

    const preventDefault = vi.fn()
    filters.onSearchKeydown({ key: 'Enter', preventDefault } as unknown as KeyboardEvent)

    expect(loadEntries).toHaveBeenCalledTimes(1)
    expect(loadEntries).toHaveBeenLastCalledWith(
      expect.objectContaining({ q: '0.5.25', page: 1 }),
    )

    // Advance past 300ms debounce — should NOT fire a duplicate request
    vi.advanceTimersByTime(500)
    expect(loadEntries).toHaveBeenCalledTimes(1)
  })

  it('applyUrlToState restores q, page, sort without triggering duplicate debounced loads', async () => {
    window.history.replaceState({}, '', '/explore?q=Forge&page=2&sort=oldest')
    const loadEntries = vi.fn()
    const filters = useEntryListFilters({
      router: createMockRouter(),
      getOwner: () => undefined,
      authState: ref<AuthState>('authenticated'),
      perPage: ref(20),
      teamsLoaded: computed(() => true),
      isTeamMember: () => true,
      ensureMyTeamsLoaded: vi.fn(),
      loadEntries,
    })

    filters.applyUrlToState()
    await Promise.resolve()
    vi.advanceTimersByTime(500)

    expect(filters.searchQuery.value).toBe('Forge')
    expect(filters.currentPage.value).toBe(2)
    expect(filters.effectiveSort.value).toBe('oldest')
    expect(loadEntries).toHaveBeenCalledTimes(0)
  })

  it('switching tabs cancels pending search debounce and fires one load', async () => {
    const loadEntries = vi.fn()
    const filters = useEntryListFilters({
      router: createMockRouter(),
      getOwner: () => undefined,
      authState: ref<AuthState>('authenticated'),
      perPage: ref(20),
      teamsLoaded: computed(() => true),
      isTeamMember: () => true,
      ensureMyTeamsLoaded: vi.fn(),
      loadEntries,
    })

    filters.searchQuery.value = 'draft'
    await Promise.resolve()
    filters.selectTab('mine')
    vi.advanceTimersByTime(500)

    expect(loadEntries).toHaveBeenCalledTimes(1)
    expect(loadEntries).toHaveBeenCalledWith(
      expect.objectContaining({ owner: 'me', q: 'draft', page: 1 }),
    )
  })

  it('resetAllFilters clears search, tags, origin filters, and sort in a single load', async () => {
    const loadEntries = vi.fn()
    const filters = useEntryListFilters({
      router: createMockRouter(),
      getOwner: () => undefined,
      authState: ref<AuthState>('authenticated'),
      perPage: ref(20),
      teamsLoaded: computed(() => true),
      isTeamMember: () => true,
      ensureMyTeamsLoaded: vi.fn(),
      loadEntries,
    })

    filters.searchQuery.value = 'C++'
    filters.currentTags.value = ['release']
    filters.currentClientType.value = 'opencode'
    filters.setSort('oldest')
    loadEntries.mockClear()

    filters.resetAllFilters()
    await Promise.resolve()
    vi.advanceTimersByTime(500)

    expect(filters.searchQuery.value).toBe('')
    expect(filters.currentTags.value).toEqual([])
    expect(filters.currentClientType.value).toBe('')
    expect(filters.effectiveSort.value).toBe('newest')
    expect(loadEntries).toHaveBeenCalledTimes(1)
  })
})
