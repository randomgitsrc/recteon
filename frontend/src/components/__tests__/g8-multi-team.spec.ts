// @contract: G8-C3
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'
import PublishView from '@/views/PublishView.vue'
import VisibilityMenu from '@/components/VisibilityMenu.vue'
import EntryCard from '@/components/EntryCard.vue'
import EntryListRow from '@/components/EntryListRow.vue'
import EntryDetailHeader from '@/components/EntryDetailHeader.vue'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useEntryListStore } from '@/stores/entryList'
import { useEntryDetailStore } from '@/stores/entryDetail'
import { ZenModeKey, IsMobileKey } from '@/composables/entryDetailKeys'
import type { Entry, Team } from '@/types'

const { pushMock } = vi.hoisted(() => ({ pushMock: vi.fn() }))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock }),
  RouterLink: { template: '<a><slot /></a>' },
}))

const TEAM_ALPHA: Team = { slug: 'alpha', name: 'Alpha', memberCount: 3 }
const TEAM_BETA: Team = { slug: 'beta', name: 'Beta', memberCount: 2 }

function makeEntry(overrides: Partial<Entry> = {}): Entry {
  return {
    id: 1,
    slug: 'multi-team-entry',
    summary: 'Multi-team entry',
    tags: [],
    status: 'active',
    files: [],
    fileCount: 1,
    isPublic: false,
    ownerId: 7,
    username: 'alice',
    expiresAt: null,
    archivedAt: null,
    createdAt: '2026-12-01T00:00:00Z',
    teamId: null,
    team: null,
    teams: [],
    ...overrides,
  }
}

describe('G8 T003: Multi-team UI, caller-scoped badges, and Team Owner remove action', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    pushMock.mockClear()
    vi.restoreAllMocks()
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('PublishView sends team_ids with is_public=false and keeps isPublic mutually exclusive', async () => {
    const authStore = useAuthStore()
    authStore.initializing = false
    authStore.user = {
      id: 7,
      username: 'alice',
      displayName: 'Alice',
      isActive: true,
      isAdmin: false,
      createdAt: '2026-01-01T00:00:00Z',
    }

    vi.spyOn(api, 'getLimits').mockResolvedValue({
      defaultExpiresIn: '15d',
      maxFileSize: 1024 * 1024,
      maxEntryFiles: 10,
      maxEntrySize: 5 * 1024 * 1024,
      maxSlugLength: 64,
      maxSummaryLength: 500,
    })
    vi.spyOn(api, 'listTeams').mockResolvedValue({
      owned: [TEAM_ALPHA],
      joined: [TEAM_BETA],
    })
    const createSpy = vi.spyOn(api, 'createEntry').mockResolvedValue({
      slug: 'multi-team-entry',
      expiresAt: null,
      pageLink: 'http://localhost/multi-team-entry',
      rawLink: 'http://localhost/multi-team-entry/raw',
      isPublic: false,
    })

    const wrapper = mount(PublishView, {
      global: {
        stubs: {
          BrandSymbol: true,
          UserMenu: true,
          ThemeToggle: true,
          QuotaUsagePanel: true,
          FileDropZone: true,
        },
      },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="publish-team-multiselect"]').exists()).toBe(true)

    // Initially public=true; checking a team flips isPublic to false
    const alphaCheck = wrapper.find('[data-testid="publish-team-checkbox-alpha"]')
    const betaCheck = wrapper.find('[data-testid="publish-team-checkbox-beta"]')
    const publicToggle = wrapper.find('[data-testid="publish-visibility-toggle"]')

    expect((publicToggle.element as HTMLInputElement).checked).toBe(true)

    await alphaCheck.setValue(true)
    await betaCheck.setValue(true)
    await flushPromises()

    expect((publicToggle.element as HTMLInputElement).checked).toBe(false)

    // Fill summary + quick paste content and submit
    await wrapper.find('[data-testid="publish-summary-input"]').setValue('Shared doc')
    await wrapper.find('[data-testid="publish-mode-quick"]').trigger('click')
    await wrapper.find('[data-testid="quick-paste-content"]').setValue('# Hello')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(createSpy).toHaveBeenCalledTimes(1)
    expect(createSpy.mock.calls[0][0]).toMatchObject({
      summary: 'Shared doc',
      is_public: false,
      team_ids: ['alpha', 'beta'],
    })
  })

  it('PublishView clears selected teams when isPublic is checked back to true', async () => {
    const authStore = useAuthStore()
    authStore.initializing = false
    authStore.user = {
      id: 7,
      username: 'alice',
      displayName: 'Alice',
      isActive: true,
      isAdmin: false,
      createdAt: '2026-01-01T00:00:00Z',
    }

    vi.spyOn(api, 'getLimits').mockResolvedValue({
      defaultExpiresIn: '15d',
      maxFileSize: 1024 * 1024,
      maxEntryFiles: 10,
      maxEntrySize: 5 * 1024 * 1024,
      maxSlugLength: 64,
      maxSummaryLength: 500,
    })
    vi.spyOn(api, 'listTeams').mockResolvedValue({
      owned: [TEAM_ALPHA],
      joined: [TEAM_BETA],
    })

    const wrapper = mount(PublishView, {
      global: {
        stubs: {
          BrandSymbol: true,
          UserMenu: true,
          ThemeToggle: true,
          QuotaUsagePanel: true,
          FileDropZone: true,
        },
      },
    })
    await flushPromises()

    const alphaCheck = wrapper.find('[data-testid="publish-team-checkbox-alpha"]')
    const publicToggle = wrapper.find('[data-testid="publish-visibility-toggle"]')

    await alphaCheck.setValue(true)
    await flushPromises()
    expect((alphaCheck.element as HTMLInputElement).checked).toBe(true)
    expect((publicToggle.element as HTMLInputElement).checked).toBe(false)

    await publicToggle.setValue(true)
    await flushPromises()
    expect((alphaCheck.element as HTMLInputElement).checked).toBe(false)
  })

  it('VisibilityMenu applies multi-team selection and emits { kind: "teams", teamSlugs, teamNames }', async () => {
    const wrapper = mount(VisibilityMenu, {
      props: {
        entry: makeEntry({ isPublic: false }),
        teams: [TEAM_ALPHA, TEAM_BETA],
      },
      attachTo: document.body,
    })

    await wrapper.find('[data-testid="visibility-toggle"]').trigger('click')
    ;(document.body.querySelector('[data-testid="visibility-item-team"]') as HTMLButtonElement).click()
    await flushPromises()
    const alphaBox = document.body.querySelector('[data-testid="visibility-team-check-alpha"]') as HTMLInputElement
    const betaBox = document.body.querySelector('[data-testid="visibility-team-check-beta"]') as HTMLInputElement
    alphaBox.checked = true
    alphaBox.dispatchEvent(new Event('change'))
    betaBox.checked = true
    betaBox.dispatchEvent(new Event('change'))
    await flushPromises()
    ;(document.body.querySelector('[data-testid="visibility-teams-apply"]') as HTMLButtonElement).click()
    await flushPromises()

    const emitted = wrapper.emitted('select')
    expect(emitted).toBeTruthy()
    expect(emitted![0][0]).toEqual({
      kind: 'teams',
      teamSlugs: ['alpha', 'beta'],
      teamNames: ['Alpha', 'Beta'],
    })
  })

  it('EntryCard and EntryListRow render caller-scoped multi-team badges for non-owner and hide when teams=[]', () => {
    const multiTeamEntry = makeEntry({
      teams: [
        { slug: 'alpha', name: 'Alpha' },
        { slug: 'beta', name: 'Beta' },
      ],
    })
    const card = mount(EntryCard, {
      props: { entry: multiTeamEntry, isOwner: false },
      global: { stubs: { BaseTag: true } },
    })
    expect(card.find('[data-testid="badge-team"]').exists()).toBe(true)
    expect(card.find('[data-testid="badge-team"]').text()).toContain('Alpha')
    expect(card.find('[data-testid="badge-team"]').text()).toContain('Beta')

    const row = mount(EntryListRow, {
      props: { entry: multiTeamEntry, isOwner: false },
      global: { stubs: { BaseTag: true } },
    })
    expect(row.find('[data-testid="badge-team"]').exists()).toBe(true)
    expect(row.find('[data-testid="badge-team"]').text()).toContain('Alpha')
    expect(row.find('[data-testid="badge-team"]').text()).toContain('Beta')

    const nonMemberEntry = makeEntry({ teams: [], team: null, teamId: null })
    const cardHidden = mount(EntryCard, {
      props: { entry: nonMemberEntry, isOwner: false },
      global: { stubs: { BaseTag: true } },
    })
    expect(cardHidden.find('[data-testid="badge-team"]').exists()).toBe(false)

    const rowHidden = mount(EntryListRow, {
      props: { entry: nonMemberEntry, isOwner: false },
      global: { stubs: { BaseTag: true } },
    })
    expect(rowHidden.find('[data-testid="badge-team"]').exists()).toBe(false)
  })

  it('EntryDetailHeader shows team badges and Team Owner remove button only for owned teams', async () => {
    const entry = makeEntry({
      teams: [
        { slug: 'alpha', name: 'Alpha' },
        { slug: 'beta', name: 'Beta' },
      ],
    })

    const wrapper = mount(EntryDetailHeader, {
      props: {
        entryTitle: 'Multi-team doc',
        isExpiredButActive: false,
        isFileTreeOpen: false,
        isTocOpen: false,
        isMarkdown: false,
        tocHeadings: [],
        isMultiFile: false,
        canCopy: true,
        showShareButton: false,
        shareDialogOpen: false,
        activeShareCount: 0,
        overflowItems: [],
        authState: 'authenticated',
        currentEntry: entry,
        slug: entry.slug,
        isOwner: false,
        ownedTeamSlugs: ['alpha'],
      },
      global: {
        provide: {
          [ZenModeKey as symbol]: ref(false),
          [IsMobileKey as symbol]: ref(false),
        },
        stubs: {
          BrandSymbol: true,
          UserMenu: true,
          ThemeToggle: true,
          AuthButton: true,
          OverflowMenu: true,
          ShareDialog: true,
          StarToggle: true,
          BaseTag: true,
          TimeDisplay: true,
          VisibilityMenu: true,
        },
      },
    })

    expect(wrapper.find('[data-testid="detail-team-badge-alpha"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="detail-team-badge-beta"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="remove-from-team-alpha"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="remove-from-team-beta"]').exists()).toBe(false)
    // Non-author Team Owner does not get visibility toggle
    expect(wrapper.find('[data-testid="visibility-toggle"]').exists()).toBe(false)

    await wrapper.find('[data-testid="remove-from-team-alpha"]').trigger('click')
    expect(wrapper.emitted('remove-from-team')).toEqual([['alpha']])
  })

  it('api.removeEntryFromTeam calls DELETE /entries/{slug}/teams/{teamSlug} and returns camelCase summary', async () => {
    const deleteSpy = vi.spyOn((api as unknown as { client: { delete: (url: string) => Promise<unknown> } }).client, 'delete')
      .mockResolvedValue({
        data: {
          ok: true,
          slug: 'my-entry',
          removed_team: 'alpha',
          remaining_team_count: 1,
        },
      })

    const result = await api.removeEntryFromTeam('my-entry', 'alpha')
    expect(deleteSpy).toHaveBeenCalledWith('/entries/my-entry/teams/alpha')
    expect(result).toEqual({
      ok: true,
      slug: 'my-entry',
      removedTeam: 'alpha',
      remainingTeamCount: 1,
    })
  })

  it('entryListStore.removeFromTeam handles real backend response without TypeError and updates team/teams', async () => {
    const entry = makeEntry({
      slug: 's',
      teamId: 10,
      team: { slug: 'team-a', name: 'Team A' },
      teams: [
        { slug: 'team-a', name: 'Team A' },
        { slug: 'team-b', name: 'Team B' },
      ],
    })
    const listStore = useEntryListStore()
    const detailStore = useEntryDetailStore()
    listStore.entries = [entry]
    detailStore.currentEntry = { ...entry }

    vi.spyOn((api as unknown as { client: { delete: (url: string) => Promise<unknown> } }).client, 'delete')
      .mockResolvedValue({
        data: {
          ok: true,
          slug: 's',
          removed_team: 'team-a',
          remaining_team_count: 1,
        },
      })

    const res = await listStore.removeFromTeam('s', 'team-a')
    expect(res).toEqual({
      ok: true,
      slug: 's',
      removedTeam: 'team-a',
      remainingTeamCount: 1,
    })
    expect(listStore.entries[0].teams).toEqual([{ slug: 'team-b', name: 'Team B' }])
    expect(listStore.entries[0].team).toEqual({ slug: 'team-b', name: 'Team B' })
    expect(listStore.entries[0].teamId).toBe(10)
    expect(detailStore.currentEntry?.teams).toEqual([{ slug: 'team-b', name: 'Team B' }])
    expect(detailStore.currentEntry?.team).toEqual({ slug: 'team-b', name: 'Team B' })
  })
})
