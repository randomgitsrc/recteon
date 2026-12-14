import { onMounted, onUnmounted, type Ref } from 'vue'

export interface UseKeyboardScrollOptions {
  /** Pixels to scroll vertically on ArrowUp / ArrowDown (default: 60) */
  lineStep?: number
  /** Pixels to scroll horizontally on ArrowLeft / ArrowRight (default: 60) */
  horizontalStep?: number
  /** Fraction of viewport height to scroll on PageUp / PageDown / Space (default: 0.85) */
  pageRatio?: number
  /** Fall back to scrolling window when the target container does not overflow vertically */
  fallbackToWindow?: boolean
}

export type ScrollTargetInput =
  | Ref<HTMLElement | null | undefined>
  | (() => HTMLElement | null | undefined)
  | HTMLElement
  | null
  | undefined

const INTERACTIVE_TAGS = new Set(['INPUT', 'TEXTAREA', 'SELECT', 'IFRAME'])

const INTERACTIVE_ROLE_SELECTOR =
  '[role="textbox"], [role="combobox"], [role="listbox"], [role="menu"], [role="slider"]'

const MODAL_SELECTOR = [
  '[role="dialog"]',
  '[role="alertdialog"]',
  '.modal-overlay',
  '.dialog-overlay',
  '.confirm-overlay',
  '.expires-overlay',
  '.login-overlay',
  '.pwd-overlay',
  '.diagram-modal',
  '.drawer-overlay',
  '.sheet-backdrop',
  '.share-sheet-backdrop',
].join(', ')

const HORIZONTAL_BLOCK_SELECTOR = 'pre, .shiki, .code-block, .code-body pre, .markdown-body pre'

const HANDLED_KEYS = new Set([
  'PageDown',
  'PageUp',
  'ArrowDown',
  'ArrowUp',
  ' ',
  'Home',
  'End',
  'ArrowRight',
  'ArrowLeft',
])

function isContentEditableElement(el: HTMLElement): boolean {
  if (el.isContentEditable) return true
  const attr = el.getAttribute('contenteditable')
  if (attr === '' || attr === 'true' || attr === 'plaintext-only') return true
  return el.closest('[contenteditable]:not([contenteditable="false"])') !== null
}

function isEditableOrInteractive(node: EventTarget | null): boolean {
  if (!node || !(node instanceof HTMLElement)) return false
  if (INTERACTIVE_TAGS.has(node.tagName)) return true
  if (isContentEditableElement(node)) return true
  if (node.closest(INTERACTIVE_ROLE_SELECTOR) !== null) return true
  return false
}

function hasOpenModal(): boolean {
  const nodes = document.querySelectorAll(MODAL_SELECTOR)
  for (const node of nodes) {
    if (node.getAttribute('aria-hidden') === 'true') continue
    if ((node as HTMLElement).style?.display === 'none') continue
    return true
  }
  return false
}

function resolveContainer(target: ScrollTargetInput): HTMLElement | null {
  if (!target) return null
  if (typeof target === 'function') return target() ?? null
  if (target instanceof HTMLElement) return target
  return target.value ?? null
}

function scrollElementBy(el: HTMLElement, top: number, left = 0): void {
  if (typeof el.scrollBy === 'function') {
    el.scrollBy({ top, left, behavior: 'auto' })
  } else {
    if (top !== 0) {
      const maxTop = Math.max(0, el.scrollHeight - el.clientHeight)
      const nextTop = el.scrollTop + top
      el.scrollTop = maxTop > 0 ? Math.max(0, Math.min(maxTop, nextTop)) : Math.max(0, nextTop)
    }
    if (left !== 0) {
      const maxLeft = Math.max(0, el.scrollWidth - el.clientWidth)
      const nextLeft = el.scrollLeft + left
      el.scrollLeft = maxLeft > 0 ? Math.max(0, Math.min(maxLeft, nextLeft)) : Math.max(0, nextLeft)
    }
  }
}

function scrollElementTo(el: HTMLElement, top: number): void {
  if (typeof el.scrollTo === 'function') {
    el.scrollTo({ top, behavior: 'auto' })
  } else {
    el.scrollTop = Math.max(0, top)
  }
}

function scrollWindowBy(top: number, left = 0): void {
  if (typeof window.scrollBy === 'function') {
    window.scrollBy({ top, left, behavior: 'auto' })
  } else {
    const doc = document.scrollingElement || document.documentElement
    if (top !== 0) doc.scrollTop = Math.max(0, doc.scrollTop + top)
    if (left !== 0) doc.scrollLeft = Math.max(0, doc.scrollLeft + left)
  }
}

function scrollWindowTo(top: number): void {
  if (typeof window.scrollTo === 'function') {
    window.scrollTo({ top, behavior: 'auto' })
  } else {
    const doc = document.scrollingElement || document.documentElement
    doc.scrollTop = Math.max(0, top)
  }
}

function findHorizontalTarget(container: HTMLElement | null): HTMLElement | null {
  const root: ParentNode = container ?? document

  // 1. Prefer an ancestor of activeElement inside container that overflows horizontally
  const active = document.activeElement
  if (active instanceof HTMLElement && (!container || container.contains(active))) {
    let curr: HTMLElement | null = active
    while (curr && curr !== container) {
      if (curr.scrollWidth > curr.clientWidth) return curr
      curr = curr.parentElement
    }
  }

  // 2. Look for horizontally overflowing code blocks inside container
  const candidates = Array.from(root.querySelectorAll<HTMLElement>(HORIZONTAL_BLOCK_SELECTOR)).filter(
    (el) => el.scrollWidth > el.clientWidth,
  )

  if (candidates.length > 0) {
    const viewTop = container ? container.getBoundingClientRect().top : 0
    const viewBottom = container
      ? container.getBoundingClientRect().bottom
      : (window.innerHeight || 0)

    if (viewBottom > viewTop) {
      let best: HTMLElement | null = null
      let bestOverlap = 0
      for (const el of candidates) {
        const rect = el.getBoundingClientRect()
        const overlap = Math.min(rect.bottom, viewBottom) - Math.max(rect.top, viewTop)
        if (overlap > bestOverlap) {
          bestOverlap = overlap
          best = el
        }
      }
      if (best) return best
    }

    return candidates[0]
  }

  // 3. Fall back to the container itself if it overflows horizontally
  if (container && container.scrollWidth > container.clientWidth) {
    return container
  }

  return null
}

export function useKeyboardScroll(
  target?: ScrollTargetInput,
  options: UseKeyboardScrollOptions = {},
) {
  const lineStep = options.lineStep ?? 60
  const horizontalStep = options.horizontalStep ?? 60
  const pageRatio = options.pageRatio ?? 0.85
  const fallbackToWindow = options.fallbackToWindow ?? false

  function handleKeydown(event: KeyboardEvent): void {
    if (!HANDLED_KEYS.has(event.key)) return
    if (event.defaultPrevented) return
    if (event.ctrlKey || event.metaKey || event.altKey) return
    if (event.shiftKey && event.key !== ' ') return
    if (isEditableOrInteractive(document.activeElement) || isEditableOrInteractive(event.target)) {
      return
    }
    if (hasOpenModal()) return

    const container = resolveContainer(target)

    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      const hTarget = findHorizontalTarget(container)
      if (!hTarget) return
      event.preventDefault()
      const delta = event.key === 'ArrowRight' ? horizontalStep : -horizontalStep
      scrollElementBy(hTarget, 0, delta)
      return
    }

    // Resolve vertical scroll target
    let verticalTarget: HTMLElement | Window | null = null
    if (container) {
      if (container.scrollHeight > container.clientHeight) {
        verticalTarget = container
      } else if (fallbackToWindow) {
        const docEl = (document.scrollingElement || document.documentElement) as HTMLElement | null
        if (docEl && docEl.scrollHeight > docEl.clientHeight) {
          verticalTarget = window
        } else {
          verticalTarget = container
        }
      } else {
        verticalTarget = container
      }
    } else if (fallbackToWindow) {
      verticalTarget = window
    }

    if (!verticalTarget) return

    event.preventDefault()

    const isWindow = verticalTarget === window
    const viewportHeight = isWindow
      ? window.innerHeight || document.documentElement.clientHeight || 600
      : (verticalTarget as HTMLElement).clientHeight || window.innerHeight || 600
    const pageStep = Math.max(100, Math.round(viewportHeight * pageRatio))

    switch (event.key) {
      case 'ArrowDown':
        if (isWindow) scrollWindowBy(lineStep)
        else scrollElementBy(verticalTarget as HTMLElement, lineStep)
        break
      case 'ArrowUp':
        if (isWindow) scrollWindowBy(-lineStep)
        else scrollElementBy(verticalTarget as HTMLElement, -lineStep)
        break
      case 'PageDown':
        if (isWindow) scrollWindowBy(pageStep)
        else scrollElementBy(verticalTarget as HTMLElement, pageStep)
        break
      case 'PageUp':
        if (isWindow) scrollWindowBy(-pageStep)
        else scrollElementBy(verticalTarget as HTMLElement, -pageStep)
        break
      case ' ': {
        const delta = event.shiftKey ? -pageStep : pageStep
        if (isWindow) scrollWindowBy(delta)
        else scrollElementBy(verticalTarget as HTMLElement, delta)
        break
      }
      case 'Home':
        if (isWindow) scrollWindowTo(0)
        else scrollElementTo(verticalTarget as HTMLElement, 0)
        break
      case 'End': {
        if (isWindow) {
          const docEl = document.scrollingElement || document.documentElement
          scrollWindowTo(docEl.scrollHeight)
        } else {
          const el = verticalTarget as HTMLElement
          scrollElementTo(el, el.scrollHeight)
        }
        break
      }
    }
  }

  let attached = false

  function attach(): void {
    if (attached) return
    window.addEventListener('keydown', handleKeydown)
    attached = true
  }

  function detach(): void {
    if (!attached) return
    window.removeEventListener('keydown', handleKeydown)
    attached = false
  }

  onMounted(() => {
    attach()
  })

  onUnmounted(() => {
    detach()
  })

  return {
    handleKeydown,
    attach,
    detach,
  }
}
