// @contract: G10-C3
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import VisibilityMenu from '@/components/VisibilityMenu.vue'
import EntryMetaTagsBar from '@/components/EntryMetaTagsBar.vue'
import { useEntryListStore } from '@/stores/entryList'
import { api } from '@/api/client'
import type { Entry, Team } from '@/types'

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

const TEAM_ALPHA: Team = { slug: 'alpha', name: 'Alpha Team', memberCount: 3 }
const TEAM_BETA: Team = { slug: 'beta', name: 'Beta Team', memberCount: 2 }

function makeEntry(overrides: Partial<Entry> = {}): Entry {
  return {
    id: 42,
    slug: 'team-entry',
    summary: 'Multi-team entry',
    isPublic: false,
    status: 'active',
    tags: ['docs'],
    createdAt: '2026-12-25T00:00:00Z',
    updatedAt: '2026-12-25T00:00:00Z',
    expiresAt: null,
    archivedAt: null,
    ownerId: 1,
    username: 'alice',
    starCount: 0,
    isStarred: false,
    files: [],
    teamId: 1,
    team: { slug: 'alpha', name: 'Alpha Team' },
    teams: [{ slug: 'alpha', name: 'Alpha Team' }],
    ...overrides,
  }
}

describe('G10-C3: Multi-team VisibilityMenu Teleport, Unified Checklist & Tab behavior', () => {
  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('teleports desktop icon/inline panels to document.body and renders unified checklist without duplicate single-team buttons', async () => {
    const wrapper = mount(VisibilityMenu, {
      props: {
        entry: makeEntry(),
        teams: [TEAM_ALPHA, TEAM_BETA],
        variant: 'icon',
      },
      attachTo: document.body,
    })

    await wrapper.find('[data-testid="visibility-toggle"]').trigger('click')
    await wrapper.vm.$nextTick()

    const menuEl = document.body.querySelector('[data-testid="visibility-menu"]')
    expect(menuEl).not.toBeNull()
    expect(wrapper.element.contains(menuEl)).toBe(false)

    ;(document.body.querySelector('[data-testid="visibility-item-team"]') as HTMLButtonElement).click()
    await wrapper.vm.$nextTick()

    // No duplicate single-team option buttons
    expect(document.body.querySelector('[data-testid="visibility-team-option-alpha"]')).toBeNull()
    expect(document.body.querySelector('[data-testid="visibility-team-option-beta"]')).toBeNull()

    // Unified checkboxes are present and pre-checked for assigned teams
    const alphaCheck = document.body.querySelector('[data-testid="visibility-team-check-alpha"]') as HTMLInputElement
    const betaCheck = document.body.querySelector('[data-testid="visibility-team-check-beta"]') as HTMLInputElement
    expect(alphaCheck.checked).toBe(true)
    expect(betaCheck.checked).toBe(false)

    // Tabbing inside the panel does NOT immediately close the menu
    alphaCheck.focus()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab' }))
    await wrapper.vm.$nextTick()
    expect(document.body.querySelector('[data-testid="visibility-menu"]')).not.toBeNull()

    // Selecting Beta and applying emits kind: 'teams'
    betaCheck.checked = true
    betaCheck.dispatchEvent(new Event('change'))
    await wrapper.vm.$nextTick()
    ;(document.body.querySelector('[data-testid="visibility-teams-apply"]') as HTMLButtonElement).click()
    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('select')?.[0]?.[0]).toEqual({
      kind: 'teams',
      teamSlugs: ['alpha', 'beta'],
      teamNames: ['Alpha Team', 'Beta Team'],
    })
    wrapper.unmount()
  })
})

describe('G10-C3: Mobile EntryMetaTagsBar team chips & remove-from-team', () => {
  it('renders team chips and emits remove-from-team for owned teams', async () => {
    const wrapper = mount(EntryMetaTagsBar, {
      props: {
        currentEntry: makeEntry({
          teams: [
            { slug: 'alpha', name: 'Alpha Team' },
            { slug: 'beta', name: 'Beta Team' },
          ],
        }),
        teams: [TEAM_ALPHA, TEAM_BETA],
        teamsFailed: false,
        isOwner: true,
        ownedTeamSlugs: ['alpha'],
      },
      global: {
        stubs: {
          'router-link': true,
          BaseTag: true,
          TimeDisplay: true,
          VisibilityMenu: true,
        },
      },
    })

    expect(wrapper.find('[data-testid="mobile-detail-team-badge-alpha"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mobile-detail-team-badge-beta"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mobile-remove-from-team-alpha"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mobile-remove-from-team-beta"]').exists()).toBe(false)

    await wrapper.find('[data-testid="mobile-remove-from-team-alpha"]').trigger('click')
    expect(wrapper.emitted('remove-from-team')).toEqual([['alpha']])
  })
})

describe('G10-C3: EntryCard/EntryListRow checkbox fix, EntryListView toast & entryList store', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('removes @click.stop.prevent from EntryCard/EntryListRow and fixes EntryListView teams toast', () => {
    const rootDir = resolve(__dirname, '../..')
    const cardVue = readFileSync(resolve(rootDir, 'components/EntryCard.vue'), 'utf-8')
    const rowVue = readFileSync(resolve(rootDir, 'components/EntryListRow.vue'), 'utf-8')
    const listViewVue = readFileSync(resolve(rootDir, 'views/EntryListView.vue'), 'utf-8')
    const storeTs = readFileSync(resolve(rootDir, 'stores/entryList.ts'), 'utf-8')

    expect(cardVue).not.toContain('@click.stop.prevent')
    expect(rowVue).not.toContain('@click.stop.prevent')
    expect(listViewVue).toContain("target.kind === 'teams'")
    expect(storeTs.split('\n').length).toBeLessThan(150)
  })

  it('guards removeFromTeam with inFlight to prevent duplicate concurrent requests', async () => {
    const store = useEntryListStore()
    let resolveReq!: (v: { ok: boolean; slug: string; removedTeam: string; remainingTeamCount: number }) => void
    const spy = vi.spyOn(api, 'removeEntryFromTeam').mockImplementation(
      () => new Promise(r => { resolveReq = r }),
    )

    const p1 = store.removeFromTeam('team-entry', 'alpha')
    const p2 = store.removeFromTeam('team-entry', 'alpha')

    expect(await p2).toBeNull()
    expect(spy).toHaveBeenCalledTimes(1)

    resolveReq({ ok: true, slug: 'team-entry', removedTeam: 'alpha', remainingTeamCount: 0 })
    await flushPromises()
    expect(await p1).toEqual({ ok: true, slug: 'team-entry', removedTeam: 'alpha', remainingTeamCount: 0 })
    expect(store.inFlight.has('team-entry')).toBe(false)
    spy.mockRestore()
  })
})
