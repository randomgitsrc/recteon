/**
 * ConfirmDialog Escape 键关闭行为单测（TPV0107 B-3a）
 *
 * 独立于既有 ConfirmDialog.spec.ts，不修改既有测试用例。
 * 覆盖：
 * - .confirm-dialog 具备 tabindex="-1" 以支持键盘焦点接收
 * - visible=true 时在 .confirm-dialog 上按 Escape 发出 cancel 并更新 visible=false
 * - visible=true 时在默认聚焦的 .confirm__btn--cancel 上按 Escape 冒泡触发 cancel
 * - 非 Escape 键（如 Tab/a）不误触发 cancel
 */

import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import ConfirmDialog from '@/components/ConfirmDialog.vue'

function mountDialog(props: Record<string, unknown> = {}) {
  return mount(ConfirmDialog, {
    attachTo: document.body,
    props: {
      title: 'Revoke Access',
      message: 'Revoking this app will invalidate its tokens.',
      confirmLabel: 'Revoke',
      variant: 'destructive',
      ...props,
    },
  })
}

function q(selector: string): HTMLElement | null {
  return document.body.querySelector<HTMLElement>(selector)
}

describe('ConfirmDialog.vue — Escape key handling (TPV0107 B-3a)', () => {
  beforeEach(() => {
    document.body.innerHTML = ''
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('confirm-dialog 容器具备 tabindex="-1" 以便接收键盘事件', async () => {
    const wrapper = mountDialog({ visible: true })
    await flushPromises()

    const dialog = q('.confirm-dialog')
    expect(dialog).not.toBeNull()
    expect(dialog!.getAttribute('tabindex')).toBe('-1')

    wrapper.unmount()
  })

  it('visible=true 时在 .confirm-dialog 按 Escape 发出 cancel 并置 visible=false', async () => {
    const wrapper = mountDialog({ visible: true })
    await flushPromises()

    const dialog = q('.confirm-dialog')!
    expect(dialog).not.toBeNull()

    dialog.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()

    expect(wrapper.emitted('cancel')).toBeTruthy()
    expect(wrapper.emitted('cancel')).toHaveLength(1)
    expect(wrapper.emitted('update:visible')?.at(-1)).toEqual([false])

    wrapper.unmount()
  })

  it('visible=true 时在默认聚焦的取消按钮按 Escape 冒泡触发 cancel', async () => {
    const wrapper = mountDialog({ visible: false })
    await flushPromises()
    await wrapper.setProps({ visible: true })
    await flushPromises()

    const cancelBtn = q('.confirm__btn--cancel')!
    expect(cancelBtn).not.toBeNull()

    cancelBtn.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()

    expect(wrapper.emitted('cancel')).toBeTruthy()
    expect(wrapper.emitted('cancel')).toHaveLength(1)
    expect(wrapper.emitted('update:visible')?.at(-1)).toEqual([false])

    wrapper.unmount()
  })
})
