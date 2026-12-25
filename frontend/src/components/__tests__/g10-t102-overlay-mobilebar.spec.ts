// @contract: G10-C2
import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { ref } from 'vue'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import EntryDetailMobileBar from '@/components/EntryDetailMobileBar.vue'
import OverflowMenu from '@/components/OverflowMenu.vue'
import TocNav from '@/components/TocNav.vue'
import { IsMobileKey, ZenModeKey } from '@/composables/entryDetailKeys'
import type { Entry, File as EntryFile, TocHeading } from '@/types'

function makeFile(overrides: Partial<EntryFile> = {}): EntryFile {
  return {
    id: 1,
    filename: 'README.md',
    path: null,
    language: 'markdown',
    size: 512,
    lineCount: 10,
    isBinary: false,
    ...overrides,
  }
}

function makeEntry(): Entry {
  return {
    id: 10,
    slug: 'multi-md',
    summary: 'Multi-file Markdown entry',
    isPublic: true,
    status: 'active',
    tags: [],
    createdAt: '2026-12-25T00:00:00Z',
    updatedAt: '2026-12-25T00:00:00Z',
    expiresAt: null,
    archivedAt: null,
    ownerId: 1,
    username: 'alice',
    starCount: 3,
    isStarred: false,
    files: [
      makeFile({ id: 1, filename: 'README.md' }),
      makeFile({ id: 2, filename: 'guide.md' }),
    ],
  }
}

const sampleHeadings: TocHeading[] = [
  { level: 1, text: 'Overview', id: 'overview' },
  { level: 2, text: 'Usage', id: 'usage' },
]

describe('G10-C2: EntryDetailMobileBar 6-slot layout (Files & TOC strictly separate)', () => {
  it('keeps Files and TOC as two separate independent buttons alongside More (⋯) in worst-case multi-file Markdown', () => {
    const wrapper = mount(EntryDetailMobileBar, {
      props: {
        isMultiFile: true,
        isMarkdown: true,
        tocHeadings: sampleHeadings,
        isBinary: false,
        canWrap: true,
        canCopy: true,
        wrapEnabled: false,
        showFileDrawer: false,
        showTocDrawer: false,
        overflowItems: [{ label: 'Download', icon: 'download', action: vi.fn() }],
        currentEntry: makeEntry(),
        sourceViewMode: false,
        isRichRenderable: true,
        authState: 'authenticated',
        activeFile: makeFile(),
        slug: 'multi-md',
        showShareButton: true,
        shareDialogOpen: false,
        activeShareCount: 1,
      },
      global: {
        provide: {
          [IsMobileKey as symbol]: ref(true),
          [ZenModeKey as symbol]: ref(false),
        },
        stubs: {
          StarToggle: { template: '<button data-testid="mobile-star-toggle">Star</button>' },
          ShareDialog: true,
        },
      },
    })

    // Files and TOC must exist as two distinct buttons
    const filesBtn = wrapper.find('[data-testid="mobile-bar-filetree-btn"]')
    const tocBtn = wrapper.find('[data-testid="mobile-bar-toc-btn"]')
    expect(filesBtn.exists()).toBe(true)
    expect(tocBtn.exists()).toBe(true)
    expect(filesBtn.element).not.toBe(tocBtn.element)

    // Secondary toggles moved out of the bar into OverflowMenu sheet
    expect(wrapper.find('[data-testid="mobile-bar-source-toggle-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="mobile-bar-wrap-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="mobile-bar-fullscreen-btn"]').exists()).toBe(false)

    // Right-side pinned actions + OverflowMenu trigger are all present (6 total controls)
    expect(wrapper.find('[data-testid="mobile-star-toggle"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mobile-bar-copy-btn"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mobile-bar-share-btn"]').exists()).toBe(true)
    const overflowTrigger = wrapper.find('[data-testid="overflow-menu-trigger"]')
    expect(overflowTrigger.exists()).toBe(true)

    const barButtons = wrapper.find('[data-testid="mobile-bottom-bar"]').findAll('button')
    expect(barButtons.length).toBeLessThanOrEqual(6)

    // OverflowMenu receives Source, Line Wrap, and Fullscreen actions
    const overflowComp = wrapper.findComponent(OverflowMenu)
    const items = overflowComp.props('items')
    const labels = items.map(i => i.label)
    expect(labels).toContain('Show source code')
    expect(labels).toContain('Enable line wrap')
    expect(labels).toContain('全屏阅读')
    expect(labels).toContain('Download')

    // Triggering sheet items emits the corresponding events
    items.find(i => i.label === 'Show source code')?.action?.()
    items.find(i => i.label === 'Enable line wrap')?.action?.()
    items.find(i => i.label === '全屏阅读')?.action?.()
    expect(wrapper.emitted('toggle-source-view')).toHaveLength(1)
    expect(wrapper.emitted('toggle-wrap')).toHaveLength(1)
    expect(wrapper.emitted('fullscreen')).toHaveLength(1)
  })
})

describe('G10-C2: OverflowMenu sheet trigger & TocNav select emission', () => {
  it('omits downward chevron on sheet variant trigger', () => {
    const sheetWrapper = mount(OverflowMenu, {
      props: { items: [], variant: 'sheet' },
    })
    expect(sheetWrapper.findAll('[data-testid="overflow-menu-trigger"] svg')).toHaveLength(1)

    const dropdownWrapper = mount(OverflowMenu, {
      props: { items: [], variant: 'dropdown' },
    })
    expect(dropdownWrapper.findAll('[data-testid="overflow-menu-trigger"] svg')).toHaveLength(2)
  })

  it('TocNav emits select with clicked heading so mobile TOC drawer closes', async () => {
    const wrapper = mount(TocNav, {
      props: { headings: sampleHeadings, activeId: null },
    })
    await wrapper.findAll('a')[1].trigger('click')
    expect(wrapper.emitted('select')).toEqual([[sampleHeadings[1]]])
  })
})

describe('G10-C2: Canonical --z-* scale, watermark, clipping & breakpoint alignment', () => {
  it('defines ordered --z-* tokens in variables.css and uses them in watermark/diagram/layout', () => {
    const rootDir = resolve(__dirname, '../..')
    const variablesCss = readFileSync(resolve(rootDir, 'styles/variables.css'), 'utf-8')
    const layoutCss = readFileSync(resolve(rootDir, 'styles/layout.css'), 'utf-8')
    const dialogsVue = readFileSync(resolve(rootDir, 'components/EntryDetailDialogs.vue'), 'utf-8')
    const diagramVue = readFileSync(resolve(rootDir, 'components/DiagramBlock.vue'), 'utf-8')

    const readToken = (name: string) => {
      const m = variablesCss.match(new RegExp(`${name}:\\s*(\\d+)`))
      expect(m, `Missing CSS token ${name}`).not.toBeNull()
      return Number(m![1])
    }

    expect(readToken('--z-watermark')).toBeLessThan(readToken('--z-sticky'))
    expect(readToken('--z-sticky')).toBeLessThan(readToken('--z-mobile-bar'))
    expect(readToken('--z-mobile-bar')).toBeLessThan(readToken('--z-drawer-backdrop'))
    expect(readToken('--z-drawer-backdrop')).toBeLessThan(readToken('--z-drawer'))
    expect(readToken('--z-drawer')).toBeLessThan(readToken('--z-dropdown'))
    expect(readToken('--z-dropdown')).toBeLessThan(readToken('--z-sheet-backdrop'))
    expect(readToken('--z-sheet-backdrop')).toBeLessThan(readToken('--z-sheet'))
    expect(readToken('--z-sheet')).toBeLessThan(readToken('--z-modal-backdrop'))
    expect(readToken('--z-modal-backdrop')).toBeLessThan(readToken('--z-modal'))
    expect(readToken('--z-modal')).toBeLessThan(readToken('--z-toast'))

    expect(dialogsVue).toContain('z-index: var(--z-watermark);')
    expect(dialogsVue).not.toContain('z-index: 9999;')
    expect(diagramVue).toContain('overflow: visible;')
    expect(layoutCss).not.toContain('max-width: 767px')
    expect(layoutCss).not.toContain('min-width: 768px')
  })
})
