<template>
  <Teleport to="body">
    <Transition name="dialog">
      <div v-if="visible" class="add-files-overlay" @click.self="close">
        <div
          class="add-files-dialog"
          data-testid="add-files-dialog"
          role="dialog"
          aria-modal="true"
          aria-labelledby="add-files-dialog-title"
          @keydown.escape="close"
        >
          <h2 id="add-files-dialog-title">添加文件</h2>
          <p class="add-files-subtitle">上传图片、文档或二进制文件并追加到当前条目。</p>

          <div v-if="duplicatePaths.length > 0" class="add-files__error" data-testid="add-files-duplicate-error" role="alert">
            <span>文件已存在，请移除或更改子目录前缀：{{ duplicatePaths.join('、') }}</span>
          </div>

          <div v-if="error" class="add-files__error" data-testid="add-files-error" role="alert">
            <span>{{ error }}</span>
            <button
              v-if="selectedFiles.length > 0 && !uploading"
              type="button"
              class="add-files__retry-btn"
              data-testid="add-files-retry-btn"
              @click="handleSubmit"
            >
              重试
            </button>
          </div>

          <div class="add-files__field">
            <label for="add-files-prefix-input">子目录前缀（可选）</label>
            <input
              id="add-files-prefix-input"
              v-model="pathPrefix"
              type="text"
              class="add-files__input"
              data-testid="add-files-prefix-input"
              placeholder="例如: assets/images"
              :disabled="uploading"
              @input="onPrefixInput"
            />
          </div>

          <FileDropZone
            :disabled="uploading"
            @files-added="onFilesAdded"
            @reject="onReject"
          />

          <ul v-if="selectedFiles.length > 0" class="add-files__list" data-testid="add-files-list">
            <li
              v-for="(file, idx) in selectedFiles"
              :key="`${file.name}:${file.size}:${idx}`"
              class="add-files__item"
            >
              <span class="add-files__name">{{ file.name }}</span>
              <span class="add-files__size">{{ formatSize(file.size) }}</span>
              <button
                type="button"
                class="add-files__remove"
                :aria-label="`Remove ${file.name}`"
                :disabled="uploading"
                @click="removeFile(idx)"
              >
                &times;
              </button>
            </li>
          </ul>

          <div v-if="uploading || uploadPercent > 0" class="add-files__progress" data-testid="add-files-progress">
            <div class="add-files__progress-bar">
              <div class="add-files__progress-fill" :style="{ width: `${uploadPercent}%` }"></div>
            </div>
            <span class="add-files__progress-text">{{ uploadPercent }}%</span>
          </div>

          <div class="add-files__actions">
            <button type="button" class="add-files__cancel" :disabled="uploading" @click="close">
              取消
            </button>
            <button
              type="button"
              class="add-files__submit"
              data-testid="add-files-submit-btn"
              :disabled="uploading || selectedFiles.length === 0 || duplicatePaths.length > 0"
              @click="handleSubmit"
            >
              {{ uploading ? `上传中... ${uploadPercent}%` : `上传 ${selectedFiles.length > 0 ? `(${selectedFiles.length})` : ''}` }}
            </button>
          </div>

          <button type="button" class="close-btn" aria-label="Close" :disabled="uploading" @click="close">&times;</button>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
// contract: G12-C2
import { computed, ref, watch } from 'vue'
import { api, extractApiErrorMessage } from '@/api/client'
import FileDropZone from '@/components/FileDropZone.vue'
import type { Entry } from '@/types'

const props = defineProps<{
  entrySlug: string
  existingPaths?: string[]
}>()

const visible = defineModel<boolean>('visible', { default: false })

const emit = defineEmits<{
  uploaded: [payload: { entry: Entry; addedPaths: string[] }]
}>()

const selectedFiles = ref<globalThis.File[]>([])
const pathPrefix = ref('')
const uploading = ref(false)
const uploadPercent = ref(0)
const error = ref<string | null>(null)
const idempotencyKey = ref<string | null>(null)

function createIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `append-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

function resetState(): void {
  selectedFiles.value = []
  pathPrefix.value = ''
  uploading.value = false
  uploadPercent.value = 0
  error.value = null
  idempotencyKey.value = null
}

watch(visible, (open) => {
  if (open) {
    resetState()
  }
})

function sanitizePrefix(raw: string): string {
  return raw
    .trim()
    .replace(/\\/g, '/')
    .replace(/^\/+|\/+$/g, '')
}

const duplicatePaths = computed<string[]>(() => {
  const existing = new Set(props.existingPaths ?? [])
  if (existing.size === 0 || selectedFiles.value.length === 0) return []
  const cleanPrefix = sanitizePrefix(pathPrefix.value)
  const dups: string[] = []
  for (const file of selectedFiles.value) {
    const targetPath = cleanPrefix ? `${cleanPrefix}/${file.name}` : file.name
    if (existing.has(targetPath)) {
      dups.push(targetPath)
    }
  }
  return dups
})

function onPrefixInput(): void {
  idempotencyKey.value = null
}

function onFilesAdded(files: globalThis.File[]): void {
  error.value = null
  const seen = new Set(selectedFiles.value.map(f => `${f.name}:${f.size}`))
  for (const file of files) {
    const key = `${file.name}:${file.size}`
    if (!seen.has(key)) {
      selectedFiles.value.push(file)
      seen.add(key)
    }
  }
  idempotencyKey.value = null
}

function onReject(reason: string): void {
  error.value = reason
}

function removeFile(index: number): void {
  selectedFiles.value.splice(index, 1)
  idempotencyKey.value = null
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

async function handleSubmit(): Promise<void> {
  if (uploading.value || selectedFiles.value.length === 0 || duplicatePaths.value.length > 0) return
  uploading.value = true
  error.value = null
  uploadPercent.value = 0

  if (!idempotencyKey.value) {
    idempotencyKey.value = createIdempotencyKey()
  }

  const cleanPrefix = sanitizePrefix(pathPrefix.value)
  const beforePaths = new Set(props.existingPaths ?? [])

  try {
    const updatedEntry = await api.appendEntryFiles(props.entrySlug, selectedFiles.value, {
      pathPrefix: cleanPrefix || undefined,
      idempotencyKey: idempotencyKey.value,
      onUploadProgress: (percent) => {
        uploadPercent.value = percent
      },
    })
    uploadPercent.value = 100
    const addedPaths = updatedEntry.files
      .map(f => f.path ?? f.filename)
      .filter((p): p is string => typeof p === 'string' && p.length > 0 && !beforePaths.has(p))
    emit('uploaded', { entry: updatedEntry, addedPaths })
    visible.value = false
  } catch (err) {
    error.value = extractApiErrorMessage(err) || '上传失败，请重试'
  } finally {
    uploading.value = false
  }
}

function close(): void {
  if (uploading.value) return
  visible.value = false
}
</script>

<style scoped>
.add-files-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.5);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: var(--z-modal-backdrop);
}

.add-files-dialog {
  position: relative;
  background: var(--c-surface);
  border: 1px solid var(--c-border-strong);
  border-radius: 14px;
  padding: var(--space-6);
  width: 480px;
  max-width: 92vw;
  max-height: 90vh;
  overflow-y: auto;
}

.add-files-dialog h2 {
  font-size: var(--font-lg);
  font-weight: 600;
  color: var(--c-text);
  margin: 0 0 var(--space-1);
}

.add-files-subtitle {
  margin: 0 0 var(--space-4);
  font-size: var(--font-sm);
  color: var(--c-text-secondary);
}

.add-files__error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  color: var(--c-error);
  font-size: var(--font-sm);
  margin-bottom: var(--space-3);
  padding: var(--space-2) var(--space-3);
  background: var(--c-error-surface);
  border-radius: var(--radius-md);
}

.add-files__retry-btn {
  flex-shrink: 0;
  border: 1px solid var(--c-error);
  background: transparent;
  color: var(--c-error);
  border-radius: var(--radius-sm);
  padding: 2px 10px;
  font-size: var(--font-xs);
  font-weight: 600;
  cursor: pointer;
}

.add-files__field {
  margin-bottom: var(--space-3);
}

.add-files__field label {
  display: block;
  font-size: var(--font-sm);
  color: var(--c-text-secondary);
  margin-bottom: var(--space-1);
}

.add-files__input {
  width: 100%;
  padding: var(--space-2) var(--space-3);
  background: var(--c-surface-lower);
  border: 1px solid var(--c-border-strong);
  border-radius: var(--radius-md);
  color: var(--c-text);
  font-size: var(--font-sm);
  font-family: var(--font-mono);
  box-sizing: border-box;
}

.add-files__input:focus {
  outline: 2px solid var(--c-accent-secondary);
  outline-offset: -2px;
}

.add-files__list {
  list-style: none;
  margin: var(--space-3) 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  max-height: 160px;
  overflow-y: auto;
}

.add-files__item {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-1) var(--space-2);
  background: var(--c-surface-lower);
  border-radius: var(--radius-sm);
  font-size: var(--font-xs);
}

.add-files__name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--c-text);
  font-family: var(--font-mono);
}

.add-files__size {
  flex-shrink: 0;
  color: var(--c-text-tertiary);
  font-family: var(--font-mono);
}

.add-files__remove {
  border: none;
  background: none;
  color: var(--c-text-tertiary);
  cursor: pointer;
  font-size: 16px;
  line-height: 1;
  padding: 0 2px;
}

.add-files__remove:hover:not(:disabled) {
  color: var(--c-error);
}

.add-files__progress {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-top: var(--space-3);
}

.add-files__progress-bar {
  flex: 1;
  height: 6px;
  border-radius: 3px;
  background: var(--c-surface-lower);
  overflow: hidden;
}

.add-files__progress-fill {
  height: 100%;
  background: var(--c-accent);
  transition: width 0.15s ease;
}

.add-files__progress-text {
  font-size: var(--font-xs);
  color: var(--c-text-secondary);
  font-family: var(--font-mono);
  min-width: 36px;
  text-align: right;
}

.add-files__actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2);
  margin-top: var(--space-4);
}

.add-files__cancel {
  padding: var(--space-2) var(--space-4);
  background: var(--c-surface-lower);
  color: var(--c-text);
  border: 1px solid var(--c-border-strong);
  border-radius: var(--radius-md);
  font-size: var(--font-sm);
  cursor: pointer;
}

.add-files__submit {
  padding: var(--space-2) var(--space-4);
  background: var(--c-accent);
  color: var(--text-on-accent);
  border: none;
  border-radius: var(--radius-md);
  font-size: var(--font-sm);
  font-weight: 600;
  cursor: pointer;
  transition: opacity var(--transition-fast);
}

.add-files__submit:hover:not(:disabled) {
  opacity: 0.9;
}

.add-files__submit:disabled,
.add-files__cancel:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.close-btn {
  position: absolute;
  top: var(--space-3);
  right: var(--space-3);
  background: none;
  border: none;
  color: var(--c-text-tertiary);
  font-size: 20px;
  cursor: pointer;
  padding: var(--space-1);
  line-height: 1;
}

.close-btn:hover:not(:disabled) {
  color: var(--c-text);
}

.dialog-enter-active,
.dialog-leave-active {
  transition: opacity 0.2s ease;
}

.dialog-enter-from,
.dialog-leave-to {
  opacity: 0;
}
</style>
