import { ref, computed, type Ref } from 'vue'
import type { Entry, EntryThread, File, ThreadAnchorType } from '@/types'

export interface ThreadComposerPreset {
  nonce: number
  anchorType: ThreadAnchorType
  filePath?: string
  startLine?: number
  endLine?: number
}

interface UseEntryThreadFocusOptions {
  currentEntry: Ref<Entry | null>
  activeFile: Ref<File | null>
  currentVersion: Ref<number | null>
  isRichRenderable: Ref<boolean>
  sourceViewMode: Ref<boolean>
  showThreads: Ref<boolean>
  selectFile: (file: File) => void
  selectVersion: (v: number) => void
}

export function useEntryThreadFocus(opts: UseEntryThreadFocusOptions) {
  let presetNonce = 0
  const composerPreset = ref<ThreadComposerPreset | null>(null)
  const focusedLines = ref<{ filePath: string; start: number; end: number } | null>(null)
  const focusedRect = ref<{ filePath: string; x: number; y: number; w: number; h: number } | null>(null)

  const activeFileKey = computed(() => opts.activeFile.value?.path ?? opts.activeFile.value?.filename ?? null)

  const activeHighlightedLines = computed(() =>
    focusedLines.value && activeFileKey.value === focusedLines.value.filePath
      ? { start: focusedLines.value.start, end: focusedLines.value.end }
      : null,
  )

  const activeHighlightedRect = computed(() =>
    focusedRect.value && activeFileKey.value === focusedRect.value.filePath
      ? { x: focusedRect.value.x, y: focusedRect.value.y, w: focusedRect.value.w, h: focusedRect.value.h }
      : null,
  )

  function handleSelectLineRange(startLine: number, endLine: number): void {
    const fp = activeFileKey.value
    if (!fp) return
    focusedLines.value = { filePath: fp, start: startLine, end: endLine }
    focusedRect.value = null
    composerPreset.value = {
      nonce: ++presetNonce,
      anchorType: 'text_line_range',
      filePath: fp,
      startLine,
      endLine,
    }
    opts.showThreads.value = true
  }

  function handleFocusThread(thread: EntryThread): void {
    if (thread.target_version && opts.currentVersion.value && thread.target_version !== opts.currentVersion.value) {
      opts.selectVersion(thread.target_version)
    }
    if (thread.file_path && opts.currentEntry.value) {
      const match = opts.currentEntry.value.files.find(
        (f) => (f.path ?? f.filename) === thread.file_path || f.filename === thread.file_path,
      )
      if (match && match.id !== opts.activeFile.value?.id) {
        opts.selectFile(match)
      }
    }
    if (thread.anchor_type === 'text_line_range' && thread.file_path && thread.anchor) {
      const start = Number(thread.anchor.start_line ?? 1)
      const end = Number(thread.anchor.end_line ?? start)
      focusedLines.value = { filePath: thread.file_path, start, end }
      focusedRect.value = null
      if (opts.isRichRenderable.value) opts.sourceViewMode.value = true
    } else if (thread.anchor_type === 'image_rect' && thread.file_path && thread.anchor) {
      const x = Number(thread.anchor.x ?? 0)
      const y = Number(thread.anchor.y ?? 0)
      const w = Number(thread.anchor.w ?? 0)
      const h = Number(thread.anchor.h ?? 0)
      focusedRect.value = { filePath: thread.file_path, x, y, w, h }
      focusedLines.value = null
    }
  }

  function clearFocus(): void {
    focusedLines.value = null
    focusedRect.value = null
    composerPreset.value = null
  }

  return {
    composerPreset,
    activeHighlightedLines,
    activeHighlightedRect,
    handleSelectLineRange,
    handleFocusThread,
    clearFocus,
  }
}
