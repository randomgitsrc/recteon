<template>
  <form class="thread-composer" data-testid="thread-composer" @submit.prevent="submit">
    <div class="composer-row">
      <label class="composer-label" for="thread-anchor-type">批注范围</label>
      <select
        id="thread-anchor-type"
        v-model="anchorType"
        class="composer-select"
        data-testid="anchor-type-select"
      >
        <option value="entry">整篇条目</option>
        <option value="file">当前文件</option>
        <option value="text_line_range">代码行范围</option>
        <option value="image_rect">图片框选区域</option>
      </select>
    </div>

    <div v-if="anchorType !== 'entry'" class="composer-row">
      <label class="composer-label" for="thread-file-path">目标文件</label>
      <input
        id="thread-file-path"
        v-model="filePath"
        type="text"
        list="thread-file-options"
        class="composer-input"
        placeholder="例如 README.md 或 images/screen.png"
        data-testid="anchor-file-path"
      />
      <datalist id="thread-file-options">
        <option v-for="p in filePaths" :key="p" :value="p" />
      </datalist>
    </div>

    <div v-if="anchorType === 'text_line_range'" class="composer-line-grid">
      <label class="composer-field">
        <span>起始行</span>
        <input
          v-model.number="startLine"
          type="number"
          min="1"
          step="1"
          class="composer-input"
          data-testid="anchor-start-line"
        />
      </label>
      <label class="composer-field">
        <span>结束行</span>
        <input
          v-model.number="endLine"
          type="number"
          min="1"
          step="1"
          class="composer-input"
          data-testid="anchor-end-line"
        />
      </label>
      <label class="composer-field composer-field-full">
        <span>引用片段（可选）</span>
        <input
          v-model="quote"
          type="text"
          class="composer-input"
          placeholder="可选：用于校验对应行内容"
          data-testid="anchor-quote"
        />
      </label>
    </div>

    <div v-if="anchorType === 'image_rect'" class="composer-row">
      <ImageRectAnnotator v-model="imageRect" :image-url="effectiveImageUrl" />
    </div>

    <div class="composer-row">
      <label class="composer-label" for="thread-body">批注 / 观察说明</label>
      <textarea
        id="thread-body"
        v-model="body"
        rows="3"
        class="composer-textarea"
        placeholder="写下批注或修改建议…（支持直接粘贴截图）"
        data-testid="thread-body-input"
        @paste="handlePaste"
      />
    </div>

    <details class="composer-row composer-attachment-drawer" :open="attachmentDrawerOpen" @toggle="attachmentDrawerOpen = ($event.target as HTMLDetailsElement).open">
      <summary class="composer-attachment-summary">+ 附图或外部观察链接（可选）</summary>
      <div class="attachment-header">
        <label class="composer-label" for="thread-attachment-ref">截图 / 外部观察引用链接（可选）</label>
        <span
          v-if="hasAttachmentRef"
          class="link-only-badge"
          data-testid="composer-link-only-badge"
        >{{ isUploadedPrivateScreenshot ? '私有截图引用' : '仅引用' }}</span>
      </div>
      <input
        id="thread-attachment-ref"
        v-model="attachmentRef"
        type="text"
        class="composer-input"
        placeholder="https://... 或 /..."
        data-testid="thread-attachment-ref-input"
        @paste="handlePaste"
      />
      <div
        v-if="showNonRedactionNotice"
        class="non-redaction-notice"
        data-testid="non-redaction-notice"
        role="note"
      >
        请勿上传含敏感信息或未脱敏的截图；圈选并非脱敏，附件不会自动脱敏
      </div>
      <div
        class="screenshot-dropzone"
        :class="{ dragging: isDraggingImage }"
        data-testid="screenshot-dropzone"
        @dragover.prevent="isDraggingImage = true"
        @dragleave.prevent="isDraggingImage = false"
        @drop.prevent="handleDrop"
      >
        <label class="screenshot-upload-label">
          <span>粘贴、拖入或选择截图（私有发布为独立批注附图引用）</span>
          <input
            type="file"
            accept="image/*"
            class="sr-only"
            data-testid="screenshot-file-input"
            @change="handleFileSelect"
          />
        </label>
        <div v-if="capturedImagePreviewUrl" class="captured-preview" data-testid="captured-screenshot-preview">
          <img :src="capturedImagePreviewUrl" alt="待上传截图预览" class="captured-thumb" />
          <div class="captured-actions">
            <span class="captured-name">{{ capturedImageFile?.name || 'screenshot.png' }}</span>
            <button
              type="button"
              class="composer-btn primary"
              :disabled="uploadingScreenshot"
              data-testid="publish-screenshot-private-btn"
              @click="publishScreenshotPrivately"
            >
              {{ uploadingScreenshot ? '私有上传中…' : '私有发布并引用' }}
            </button>
            <button
              type="button"
              class="composer-btn secondary"
              data-testid="clear-screenshot-btn"
              @click="clearCapturedScreenshot"
            >
              清除
            </button>
          </div>
        </div>
        <div v-if="screenshotError" class="composer-error" data-testid="screenshot-error" role="alert">
          {{ screenshotError }}
        </div>
      </div>
    </details>

    <div v-if="validationError" class="composer-error" data-testid="composer-error" role="alert">
      {{ validationError }}
    </div>

    <div class="composer-actions">
      <button
        type="button"
        class="composer-btn secondary"
        data-testid="composer-cancel-btn"
        @click="$emit('cancel')"
      >
        取消
      </button>
      <button
        type="submit"
        class="composer-btn primary"
        :disabled="submitting"
        data-testid="composer-submit-btn"
      >
        {{ submitting ? '提交中…' : '发布批注' }}
      </button>
    </div>
  </form>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import ImageRectAnnotator, { type NormalizedRect } from '@/components/ImageRectAnnotator.vue'
import { useAuthStore } from '@/stores/auth'
import type { CreateThreadRequest, ThreadAnchorType } from '@/types'

const props = withDefaults(defineProps<{
  targetVersion: number
  filePaths?: string[]
  defaultFilePath?: string | null
  imageUrl?: string | null
  fileImageUrls?: Record<string, string>
  presetAnchor?: {
    nonce: number
    anchorType: ThreadAnchorType
    filePath?: string
    startLine?: number
    endLine?: number
  } | null
  submitting?: boolean
}>(), {
  filePaths: () => [],
  defaultFilePath: null,
  imageUrl: null,
  fileImageUrls: () => ({}),
  presetAnchor: null,
  submitting: false,
})

const emit = defineEmits<{
  submit: [payload: CreateThreadRequest]
  cancel: []
}>()

const UNSAFE_SCHEME_RE = /^\s*(javascript|vbscript|data)\s*:/i
const WHITESPACE_OR_CTRL_RE = /[\x00-\x20\x7f]/

function isSafeAttachmentRef(raw: string): boolean {
  if (!raw) return true
  if (raw.length > 500) return false
  if (WHITESPACE_OR_CTRL_RE.test(raw)) return false
  if (UNSAFE_SCHEME_RE.test(raw)) return false
  const lower = raw.toLowerCase()
  if (lower.startsWith('https://') || lower.startsWith('http://')) return true
  if (raw.startsWith('/') && !raw.startsWith('//')) {
    const nextSlash = raw.indexOf('/', 1)
    const prefix = nextSlash !== -1 ? raw.slice(0, nextSlash) : raw
    return !prefix.includes(':')
  }
  return false
}

const anchorType = ref<ThreadAnchorType>('entry')
const filePath = ref(props.defaultFilePath ?? '')
const startLine = ref(1)
const endLine = ref(1)
const quote = ref('')
const imageRect = ref<NormalizedRect>({ x: 0.1, y: 0.1, w: 0.3, h: 0.2 })
const body = ref('')
const attachmentRef = ref('')
const attachmentDrawerOpen = ref(false)

watch(
  () => props.presetAnchor,
  (preset) => {
    if (!preset) return
    anchorType.value = preset.anchorType
    if (preset.filePath) filePath.value = preset.filePath
    if (typeof preset.startLine === 'number' && preset.startLine >= 1) {
      startLine.value = preset.startLine
    }
    if (typeof preset.endLine === 'number' && preset.endLine >= 1) {
      endLine.value = preset.endLine
    }
  },
  { immediate: true },
)
const capturedImageFile = ref<File | null>(null)
const capturedImagePreviewUrl = ref<string | null>(null)
const uploadingScreenshot = ref(false)
const isDraggingImage = ref(false)
const screenshotError = ref<string | null>(null)
const validationError = ref<string | null>(null)
const authStore = (() => {
  try {
    return useAuthStore()
  } catch {
    return null
  }
})()

watch(() => props.defaultFilePath, (val) => {
  if (val && !filePath.value) filePath.value = val
})

const IMAGE_RECT_EXT_RE = /\.(png|jpe?g)$/i
const uploadedPrivateScreenshotRef = ref<string | null>(null)
const hasAttachmentRef = computed(() => attachmentRef.value.trim().length > 0)
const isUploadedPrivateScreenshot = computed(
  () => Boolean(uploadedPrivateScreenshotRef.value && attachmentRef.value.trim() === uploadedPrivateScreenshotRef.value),
)
const effectiveImageUrl = computed(() => {
  const target = filePath.value.trim()
  if (target && props.fileImageUrls && props.fileImageUrls[target]) {
    return props.fileImageUrls[target]
  }
  if (!target || target === (props.defaultFilePath ?? '').trim()) {
    return props.imageUrl
  }
  return null
})
const showNonRedactionNotice = computed(
  () => hasAttachmentRef.value || Boolean(capturedImageFile.value) || anchorType.value === 'image_rect',
)

function revokePreviewUrl(): void {
  if (capturedImagePreviewUrl.value && capturedImagePreviewUrl.value.startsWith('blob:')) {
    try {
      URL.revokeObjectURL(capturedImagePreviewUrl.value)
    } catch {
      // ignore
    }
  }
}

function stageScreenshotFile(file: File): void {
  screenshotError.value = null
  if (!file.type.startsWith('image/')) {
    screenshotError.value = '仅支持图片文件（PNG/JPEG/WebP/GIF 等）'
    return
  }
  revokePreviewUrl()
  capturedImageFile.value = file
  try {
    capturedImagePreviewUrl.value = typeof URL !== 'undefined' && URL.createObjectURL ? URL.createObjectURL(file) : null
  } catch {
    capturedImagePreviewUrl.value = null
  }
}

function clearCapturedScreenshot(): void {
  revokePreviewUrl()
  capturedImageFile.value = null
  capturedImagePreviewUrl.value = null
  screenshotError.value = null
}

function handleFileSelect(ev: Event): void {
  const input = ev.target as HTMLInputElement | null
  const file = input?.files?.[0]
  if (file) stageScreenshotFile(file)
}

function handleDrop(ev: DragEvent): void {
  isDraggingImage.value = false
  const file = ev.dataTransfer?.files?.[0]
  if (file) stageScreenshotFile(file)
}

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const result = String(reader.result || '')
      const commaIdx = result.indexOf(',')
      resolve(commaIdx >= 0 ? result.slice(commaIdx + 1) : result)
    }
    reader.onerror = () => reject(reader.error || new Error('Failed to read image'))
    reader.readAsDataURL(file)
  })
}

async function publishScreenshotPrivately(): Promise<void> {
  const file = capturedImageFile.value
  if (!file) return
  screenshotError.value = null
  // R04: Explicitly block private screenshot capture when unauthenticated — never fall back to public.
  if (authStore && authStore.authState !== 'authenticated') {
    screenshotError.value = '未登录或无私有上传权限，已阻止私有截图采集（不会降级为公开）'
    return
  }
  uploadingScreenshot.value = true
  try {
    const contentBase64 = await fileToBase64(file)
    const safeName = (file.name || 'screenshot.png').replace(/[^a-zA-Z0-9._-]/g, '_')
    const resp = await fetch('/api/v1/entries', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        summary: `Screenshot capture: ${safeName}`,
        is_public: false,
        files: [{ filename: safeName, content_base64: contentBase64, is_primary: true }],
      }),
    })
    if (resp.status === 401 || resp.status === 403) {
      screenshotError.value = '未登录或无私有上传权限，已阻止私有截图采集（不会降级为公开）'
      return
    }
    if (!resp.ok) {
      screenshotError.value = `私有截图上传失败（HTTP ${resp.status}），请稍后重试或改用仅引用链接`
      return
    }
    const created = (await resp.json()) as {
      slug?: string
      is_public?: boolean
      files?: Array<{ id?: number }>
    }
    if (created.is_public === true) {
      screenshotError.value = '服务端返回了公开条目，已阻止作为私有截图引用'
      return
    }
    const slug = created.slug
    const firstFileId = created.files?.[0]?.id
    if (!slug) {
      screenshotError.value = '上传响应缺少条目标识'
      return
    }
    const privateUrl = firstFileId
      ? `/api/v1/entries/${slug}/files/${firstFileId}/content`
      : `/${slug}`
    attachmentRef.value = privateUrl
    uploadedPrivateScreenshotRef.value = privateUrl
  } catch {
    screenshotError.value = '私有截图上传失败，当前无可用字节通道；可改为粘贴仅引用链接'
  } finally {
    uploadingScreenshot.value = false
  }
}

function handlePaste(ev: ClipboardEvent): void {
  const items = ev.clipboardData?.items
  if (!items) return
  for (let i = 0; i < items.length; i++) {
    if (items[i].type.startsWith('image/')) {
      const file = items[i].getAsFile?.()
      if (file) {
        stageScreenshotFile(file)
        return
      }
    }
  }
  const text = ev.clipboardData?.getData('text/plain')?.trim() ?? ''
  if (text && (text.startsWith('https://') || text.startsWith('http://') || text.startsWith('/'))) {
    if (!attachmentRef.value.trim() && isSafeAttachmentRef(text)) {
      attachmentRef.value = text
    }
  }
}

onBeforeUnmount(() => revokePreviewUrl())

function submit(): void {
  validationError.value = null
  const trimmedBody = body.value.trim()
  if (!trimmedBody) {
    validationError.value = '请输入批注内容'
    return
  }

  const trimmedAtt = attachmentRef.value.trim()
  if (trimmedAtt && !isSafeAttachmentRef(trimmedAtt)) {
    validationError.value = '引用链接仅支持 https://、http:// 或相对路径 /...'
    return
  }

  const payload: CreateThreadRequest = {
    target_version: props.targetVersion,
    anchor_type: anchorType.value,
    body: trimmedBody,
    attachment_ref: trimmedAtt || null,
  }

  if (anchorType.value !== 'entry') {
    const trimmedPath = filePath.value.trim()
    if (!trimmedPath) {
      validationError.value = '请指定目标文件路径'
      return
    }
    payload.file_path = trimmedPath
  }

  if (anchorType.value === 'text_line_range') {
    if (!Number.isInteger(startLine.value) || !Number.isInteger(endLine.value) || startLine.value < 1 || endLine.value < startLine.value) {
      validationError.value = '请输入有效的 1-indexed 行号范围（start_line <= end_line）'
      return
    }
    const anchor: Record<string, unknown> = {
      start_line: startLine.value,
      end_line: endLine.value,
    }
    if (quote.value.trim()) anchor.quote = quote.value.trim()
    payload.anchor = anchor
  } else if (anchorType.value === 'image_rect') {
    const targetPath = filePath.value.trim()
    if (!IMAGE_RECT_EXT_RE.test(targetPath)) {
      validationError.value = '图片区域批注 (image_rect) 必须指向当前条目中的 PNG 或 JPEG 图片文件'
      return
    }
    const { x, y, w, h } = imageRect.value
    if (x < 0 || y < 0 || w <= 0 || h <= 0 || x + w > 1.000001 || y + h > 1.000001) {
      validationError.value = '图片区域坐标须在归一化范围 [0, 1] 内'
      return
    }
    payload.anchor = { x, y, w, h }
  }

  emit('submit', payload)
}
</script>

<style scoped>
.thread-composer {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border-bottom: 1px solid var(--c-border);
  background: var(--c-surface-lower);
}

.composer-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.composer-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--c-text-secondary);
}

.composer-select,
.composer-input,
.composer-textarea {
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--c-border);
  border-radius: 5px;
  background: var(--c-surface);
  color: var(--c-text);
  font-size: 12px;
  box-sizing: border-box;
}

.composer-textarea {
  resize: vertical;
  font-family: inherit;
}

.composer-line-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.composer-field {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 11px;
  color: var(--c-text-secondary);
}

.composer-field-full {
  grid-column: 1 / -1;
}

.attachment-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.link-only-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--c-accent-surface);
  color: var(--c-accent);
  font-size: 10px;
  font-weight: 600;
}

.screenshot-dropzone { border: 1px dashed var(--c-border); border-radius: var(--radius-md); padding: 8px 10px; display: flex; flex-direction: column; gap: 6px; background: var(--c-surface-lower); }
.screenshot-dropzone.dragging { border-color: var(--c-accent); background: var(--c-accent-surface); }
.screenshot-upload-label { font-size: 11px; color: var(--c-text-secondary); cursor: pointer; }
.captured-preview { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.captured-thumb { width: 56px; height: 42px; object-fit: cover; border-radius: 4px; border: 1px solid var(--c-border); }
.captured-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.captured-name { font-size: 11px; color: var(--c-text); font-family: var(--font-mono); }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border-width: 0; }
.non-redaction-notice {
  padding: 6px 8px;
  border-radius: 5px;
  border: 1px solid var(--c-warning, #d97706);
  background: var(--c-warning-surface, rgba(217, 119, 6, 0.1));
  color: var(--c-warning, #b45309);
  font-size: 11px;
  line-height: 1.4;
}

.paste-hint {
  font-size: 11px;
  color: var(--c-text-secondary);
}

.composer-error {
  font-size: 11px;
  color: var(--c-error, #dc2626);
}

.composer-actions {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
}

.composer-btn {
  padding: 5px 12px;
  border-radius: 5px;
  font-size: 12px;
  cursor: pointer;
  border: 1px solid var(--c-border);
}

.composer-btn.secondary {
  background: var(--c-surface);
  color: var(--c-text-secondary);
}

.composer-btn.primary {
  background: var(--c-accent);
  border-color: var(--c-accent);
  color: var(--text-on-accent, #fff);
}

.composer-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.composer-attachment-drawer { border: 1px solid var(--c-border); border-radius: var(--radius-md); padding: 8px 10px; background: var(--c-bg-subtle, rgba(0,0,0,0.02)); }
.composer-attachment-summary { cursor: pointer; font-size: 12px; font-weight: 500; color: var(--c-text-secondary); user-select: none; }
.composer-attachment-drawer[open] .composer-attachment-summary { margin-bottom: 8px; }
</style>
