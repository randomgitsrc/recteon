// @contract: G9-C1
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import EntryOriginAuditPanel from '@/components/EntryOriginAuditPanel.vue'

const mockGetEntry = vi.fn()

vi.mock('@/api/client', () => ({
  api: {
    getEntry: (...args: unknown[]) => mockGetEntry(...args),
  },
}))

describe('EntryOriginAuditPanel', () => {
  beforeEach(() => {
    document.body.innerHTML = ''
    vi.clearAllMocks()
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('does not render modal when open is false and does not fetch audit events', async () => {
    const wrapper = mount(EntryOriginAuditPanel, {
      props: {
        open: false,
        slug: 'demo-entry',
        origin: {
          created_by: { display_label: 'Claude Code', auth_type: 'api_key', client_type: 'mcp' },
        },
      },
      attachTo: document.body,
    })
    await flushPromises()

    expect(document.querySelector('[data-testid="origin-audit-panel"]')).toBeNull()
    expect(mockGetEntry).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('renders modal, lazily fetches audit events on open, and dismisses on backdrop/Escape/close', async () => {
    mockGetEntry.mockResolvedValue({
      auditEvents: [
        {
          id: 1,
          action: 'entry.created',
          actor_auth_type: 'api_key',
          actor_snapshot: { display_label: 'Claude Code' },
          mcp_tool_name: 'recteon_create_entry',
          created_at: new Date().toISOString(),
        },
      ],
    })

    const wrapper = mount(EntryOriginAuditPanel, {
      props: {
        open: false,
        slug: 'demo-entry',
        origin: {
          created_by: { display_label: 'Claude Code', auth_type: 'api_key', client_type: 'mcp' },
          declared_context: { workspace: 'recteon' },
        },
      },
      attachTo: document.body,
    })

    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(document.querySelector('[data-testid="origin-audit-panel"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="origin-created-by"]')?.textContent).toContain('Claude Code')
    expect(document.querySelector('[data-testid="origin-declared-context"]')?.textContent).toContain('recteon')
    expect(mockGetEntry).toHaveBeenCalledWith('demo-entry', undefined, true)
    expect(document.querySelector('[data-testid="audit-event-list"]')?.textContent).toContain('entry.created')

    // Escape closes modal
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(wrapper.emitted('update:open')?.[0]).toEqual([false])

    // Close button emits false
    ;(document.querySelector('[data-testid="origin-audit-close-btn"]') as HTMLElement).click()
    await flushPromises()
    expect(wrapper.emitted('update:open')?.[1]).toEqual([false])

    // Backdrop click emits false
    ;(document.querySelector('[data-testid="origin-audit-backdrop"]') as HTMLElement).click()
    await flushPromises()
    expect(wrapper.emitted('update:open')?.[2]).toEqual([false])

    wrapper.unmount()
  })

  it('resets audit state when slug changes', async () => {
    mockGetEntry
      .mockResolvedValueOnce({
        auditEvents: [
          {
            id: 1,
            action: 'entry.created',
            actor_auth_type: 'session',
            actor_snapshot: { display_label: 'Alice' },
            created_at: new Date().toISOString(),
          },
        ],
      })
      .mockResolvedValueOnce({
        auditEvents: [],
      })

    const wrapper = mount(EntryOriginAuditPanel, {
      props: {
        open: false,
        slug: 'entry-a',
        origin: { created_by: { display_label: 'Alice' } },
      },
      attachTo: document.body,
    })

    await wrapper.setProps({ open: true })
    await flushPromises()
    expect(document.querySelector('[data-testid="audit-event-list"]')?.textContent).toContain('entry.created')

    await wrapper.setProps({ slug: 'entry-b', open: false })
    await flushPromises()
    expect(document.querySelector('[data-testid="audit-event-list"]')).toBeNull()

    await wrapper.setProps({ open: true })
    await flushPromises()
    expect(mockGetEntry).toHaveBeenCalledWith('entry-b', undefined, true)
    wrapper.unmount()
  })
})
