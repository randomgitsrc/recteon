// contract: G11-C5
import { nextTick, watch, type Ref } from 'vue'

const SCROLL_STORAGE_PREFIX = 'recteon:entry-list-scroll:'

export interface UseEntryListScrollOptions {
  listContainerRef: Ref<HTMLElement | null>
  getOwner: () => string | undefined
  loading: Ref<boolean>
  entryCount: Ref<number>
}

export function useEntryListScroll(options: UseEntryListScrollOptions) {
  const { listContainerRef, getOwner, loading, entryCount } = options
  let pendingScrollRestore: number | null = null

  function getScrollStorageKey(): string {
    const owner = getOwner()
    const path = owner ? `/users/${owner}` : (window.location.pathname || '/explore')
    return `${SCROLL_STORAGE_PREFIX}${path}${window.location.search}`
  }

  function getCurrentScrollY(): number {
    const el = listContainerRef.value
    if (el && el.scrollTop > 0) return el.scrollTop
    return window.scrollY || document.documentElement?.scrollTop || 0
  }

  function saveScrollPosition(): void {
    const y = getCurrentScrollY()
    try {
      if (y > 0) {
        sessionStorage.setItem(getScrollStorageKey(), String(y))
      } else {
        sessionStorage.removeItem(getScrollStorageKey())
      }
    } catch {
      // ignore storage errors
    }
  }

  function readSavedScrollPosition(): number | null {
    try {
      const raw = sessionStorage.getItem(getScrollStorageKey())
      if (raw === null) return null
      const parsed = Number(raw)
      return Number.isFinite(parsed) && parsed > 0 ? parsed : null
    } catch {
      return null
    }
  }

  function restoreScrollPosition(): void {
    if (pendingScrollRestore === null) return
    const targetY = pendingScrollRestore
    pendingScrollRestore = null
    const el = listContainerRef.value
    if (el && el.scrollHeight > el.clientHeight) {
      if (typeof el.scrollTo === 'function') {
        el.scrollTo({ top: targetY, behavior: 'auto' })
      } else {
        el.scrollTop = targetY
      }
    } else {
      if (typeof window.scrollTo === 'function') {
        window.scrollTo({ top: targetY, behavior: 'auto' })
      }
      if (document.documentElement) {
        document.documentElement.scrollTop = targetY
      }
    }
  }

  function handleWindowScroll(): void {
    if (pendingScrollRestore === null) {
      saveScrollPosition()
    }
  }

  function initScrollRestore(): void {
    pendingScrollRestore = readSavedScrollPosition()
    if (!loading.value && pendingScrollRestore !== null) {
      nextTick().then(() => restoreScrollPosition())
    }
  }

  function persistScrollOnUnmount(): void {
    if (getCurrentScrollY() > 0) {
      saveScrollPosition()
    }
  }

  watch([loading, entryCount], async ([isLoading, count]) => {
    if (!isLoading && count > 0 && pendingScrollRestore !== null) {
      await nextTick()
      restoreScrollPosition()
    }
  })

  return {
    handleWindowScroll,
    initScrollRestore,
    persistScrollOnUnmount,
  }
}
