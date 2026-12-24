<template>
  <div class="binary-file-card" data-testid="binary-file-card">
    <div class="binary-card-inner">
      <FileArchiveIcon :size="40" class="binary-card-icon" />
      <h3 class="binary-card-name">{{ file.filename }}</h3>
      <p v-if="file.path && file.path !== file.filename" class="binary-card-path">{{ file.path }}</p>
      <p class="binary-card-meta">{{ mimeLabel }} · {{ sizeLabel }}</p>
      <p class="binary-card-hint">该文件为二进制或非 UTF-8 原始字节文件，不支持直接文本预览。</p>
      <button
        type="button"
        class="binary-download-btn"
        data-testid="binary-download-btn"
        @click="downloadFile()"
      >
        <DownloadIcon :size="16" />
        <span>下载原始文件</span>
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { Download as DownloadIcon, FileArchive as FileArchiveIcon } from 'lucide-vue-next'
import type { File } from '@/types'
import { guessMimeType } from '@/utils/mime'

const props = defineProps<{
  file: File
  downloadFile: () => void
}>()

const mimeLabel = computed(() => guessMimeType(props.file.filename) || 'application/octet-stream')

const sizeLabel = computed(() => {
  const bytes = props.file.size ?? 0
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${bytes} B`
})
</script>

<style scoped>
.binary-file-card { display: flex; align-items: center; justify-content: center; min-height: 280px; padding: var(--space-6); }
.binary-card-inner { display: flex; flex-direction: column; align-items: center; text-align: center; max-width: 420px; padding: var(--space-6); border: 1px solid var(--c-border); border-radius: var(--radius-md); background: var(--c-surface); gap: var(--space-2); }
.binary-card-icon { color: var(--c-text-secondary); margin-bottom: var(--space-1); }
.binary-card-name { margin: 0; font-size: var(--font-base); font-weight: 600; word-break: break-all; }
.binary-card-path { margin: 0; font-size: var(--font-xs); color: var(--c-text-secondary); word-break: break-all; }
.binary-card-meta { margin: 0; font-size: var(--font-xs); color: var(--c-text-secondary); }
.binary-card-hint { margin: var(--space-2) 0; font-size: var(--font-sm); color: var(--c-text-secondary); }
.binary-download-btn { display: inline-flex; align-items: center; gap: var(--space-2); padding: var(--space-2) var(--space-4); border: none; border-radius: var(--radius-md); background: var(--c-accent, var(--accent-color)); color: var(--text-on-accent, #fff); font-size: var(--font-sm); font-weight: 500; cursor: pointer; }
.binary-download-btn:hover { opacity: 0.9; }
</style>
