<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="pub-rev-overlay"
      data-testid="publish-revision-overlay"
      @click.self="close"
    >
      <div
        class="pub-rev-dialog"
        data-testid="publish-revision-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="publish-revision-title"
        @keydown.escape="close"
      >
        <div class="pub-rev-header">
          <div>
            <h2 id="publish-revision-title" class="pub-rev-title">发布新版</h2>
            <p class="pub-rev-subtitle">
              基于基线版本 <strong>v{{ baselineVersion }}</strong> 原子提交新版本（未修改文件将自动继承）。
            </p>
          </div>
          <button
            type="button"
            class="pub-rev-close"
            aria-label="Close"
            :disabled="submitting"
            @click="close"
          >
            &times;
          </button>
        </div>

        <div class="pub-rev-body">
          <!-- Conflict banner preserving user draft -->
          <div
            v-if="conflictInfo"
            class="pub-rev-conflict"
            data-testid="publish-revision-conflict-banner"
            role="alert"
          >
            <p class="pub-rev-conflict-text">
              检测到版本冲突：{{ conflictInfo.message }}
              <template v-if="conflictInfo.currentVersion != null">
                （当前最新版本：<strong>v{{ conflictInfo.currentVersion }}</strong>）
              </template>
              。你的草稿已保留。
            </p>
            <button
              type="button"
              class="pub-rev-refresh-btn"
              data-testid="publish-revision-refresh-baseline-btn"
              :disabled="refreshing"
              @click="refreshBaseline"
            >
              {{ refreshing ? '刷新中…' : '刷新基线' }}
            </button>
          </div>

          <div
            v-else-if="error"
            class="pub-rev-error"
            data-testid="publish-revision-error"
            role="alert"
          >
            {{ error }}
          </div>

          <!-- Commit message -->
          <div class="pub-rev-field">
            <label for="pub-rev-message">变更说明（可选）</label>
            <input
              id="pub-rev-message"
              v-model="message"
              type="text"
              class="pub-rev-input"
              data-testid="publish-revision-message-input"
              placeholder="例如: 更新图表并修复 README 路径"
              :disabled="submitting"
            />
          </div>

          <!-- Upload / replace files -->
          <div class="pub-rev-field">
            <label for="pub-rev-files">上传新文件 / 覆盖已有文件</label>
            <input
              id="pub-rev-files"
              type="file"
              multiple
              class="pub-rev-file-input"
              data-testid="publish-revision-file-input"
              :disabled="submitting"
              @change="onFileInputChange"
            />
            <ul v-if="selectedFiles.length > 0" class="pub-rev-list" data-testid="publish-revision-selected-files">
              <li v-for="(item, idx) in selectedFiles" :key="`${item.path}:${idx}`" class="pub-rev-item">
                <input
                  v-model="item.path"
                  type="text"
                  class="pub-rev-path-input"
                  :data-testid="`publish-revision-upload-path-${idx}`"
                  :disabled="submitting"
                />
                <button
                  type="button"
                  class="pub-rev-chip-btn"
                  :aria-label="`Remove upload ${item.path}`"
                  :disabled="submitting"
                  @click="removeSelectedFile(idx)"
                >
                  移除
                </button>
              </li>
            </ul>
          </div>

          <!-- Existing files: rename or remove -->
          <div v-if="existingPaths.length > 0" class="pub-rev-field">
            <label>现有文件操作（重命名 / 移除 / 未改动自动继承）</label>
            <ul class="pub-rev-list" data-testid="publish-revision-existing-list">
              <li
                v-for="path in existingPaths"
                :key="path"
                class="pub-rev-item"
                :class="{ removed: removedSet.has(path) }"
                :data-testid="`publish-revision-existing-${path}`"
              >
                <span class="pub-rev-existing-name">{{ path }}</span>
                <input
                  v-if="!removedSet.has(path)"
                  :value="renameMap[path] ?? ''"
                  type="text"
                  class="pub-rev-path-input"
                  :placeholder="`重命名为…`"
                  :data-testid="`publish-revision-rename-${path}`"
                  :disabled="submitting"
                  @input="setRename(path, ($event.target as HTMLInputElement).value)"
                />
                <button
                  type="button"
                  class="pub-rev-chip-btn"
                  :class="{ active: removedSet.has(path) }"
                  :data-testid="`publish-revision-toggle-remove-${path}`"
                  :disabled="submitting"
                  @click="toggleRemove(path)"
                >
                  {{ removedSet.has(path) ? '撤销移除' : '移除' }}
                </button>
              </li>
            </ul>
          </div>

          <!-- Primary file preview selector -->
          <div class="pub-rev-field">
            <label for="pub-rev-primary">主预览文件</label>
            <select
              id="pub-rev-primary"
              v-model="primaryFile"
              class="pub-rev-input"
              data-testid="publish-revision-primary-select"
              :disabled="submitting"
            >
              <option value="">（保持默认）</option>
              <option v-for="p in candidatePrimaryPaths" :key="p" :value="p">{{ p }}</option>
            </select>
          </div>

          <!-- Exposure confirmation -->
          <div
            v-if="requiresExposureConfirmation"
            class="pub-rev-exposure"
            data-testid="publish-revision-exposure-warning"
          >
            <label class="pub-rev-exposure-label">
              <input
                v-model="exposureConfirmed"
                type="checkbox"
                data-testid="publish-revision-exposure-checkbox"
                :disabled="submitting"
              />
              <span>
                此条目当前为<strong>{{ exposureLabel }}</strong>，我已确认新版本内容适合对外展示。
              </span>
            </label>
          </div>
        </div>

        <div class="pub-rev-footer">
          <button type="button" class="pub-rev-cancel" :disabled="submitting" @click="close">
            取消
          </button>
          <button
            type="button"
            class="pub-rev-submit"
            data-testid="publish-revision-submit-btn"
            :disabled="submitting || !canSubmit"
            @click="handleSubmit"
          >
            {{ submitting ? '发布中…' : '发布新版本' }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { api, extractApiErrorMessage } from '@/api/client'
import type { CreateRevisionRequest, CreateRevisionResponse, RevisionRenameItem } from '@/types'

interface SelectedUploadItem {
  path: string
  file: globalThis.File
}

const props = withDefaults(defineProps<{
  entrySlug: string
  entryUid?: string | null
  headVersion?: number
  audienceGeneration?: number
  existingPaths?: string[]
  isPublic?: boolean
  teamCount?: number
  audienceWidens?: boolean
}>(), {
  entryUid: null,
  headVersion: 1,
  audienceGeneration: 1,
  existingPaths: () => [],
  isPublic: false,
  teamCount: 0,
  audienceWidens: false,
})

const visible = defineModel<boolean>('visible', { default: false })

const emit = defineEmits<{
  published: [result: CreateRevisionResponse]
  'baseline-refreshed': [newVersion: number]
}>()

const baselineVersion = ref(props.headVersion)
const baselineAudienceGen = ref(props.audienceGeneration)
const message = ref('')
const selectedFiles = ref<SelectedUploadItem[]>([])
const renameMap = reactive<Record<string, string>>({})
const removedPaths = ref<string[]>([])
const primaryFile = ref('')
const exposureConfirmed = ref(false)
const submitting = ref(false)
const refreshing = ref(false)
const error = ref<string | null>(null)
const conflictInfo = ref<{ message: string; currentVersion: number | null } | null>(null)

const removedSet = computed(() => new Set(removedPaths.value))

const requiresExposureConfirmation = computed(
  () => Boolean(props.isPublic || props.teamCount > 0 || props.audienceWidens),
)

const exposureLabel = computed(() => {
  if (props.isPublic) return '公开可见'
  if (props.teamCount > 0) return '团队共享可见'
  return '扩大的受众范围'
})

const candidatePrimaryPaths = computed<string[]>(() => {
  const result = new Set<string>()
  for (const p of props.existingPaths) {
    if (removedSet.value.has(p)) continue
    const renamed = (renameMap[p] ?? '').trim()
    result.add(renamed || p)
  }
  for (const item of selectedFiles.value) {
    if (item.path.trim()) result.add(item.path.trim())
  }
  return Array.from(result)
})

const hasChanges = computed(() => {
  const hasRenames = Object.entries(renameMap).some(
    ([src, dst]) => !removedSet.value.has(src) && dst.trim() && dst.trim() !== src,
  )
  return (
    selectedFiles.value.length > 0 ||
    hasRenames ||
    removedPaths.value.length > 0 ||
    primaryFile.value.trim().length > 0
  )
})

const canSubmit = computed(() => {
  if (!hasChanges.value) return false
  if (requiresExposureConfirmation.value && !exposureConfirmed.value) return false
  return true
})

function resetDraft(): void {
  baselineVersion.value = props.headVersion
  baselineAudienceGen.value = props.audienceGeneration
  message.value = ''
  selectedFiles.value = []
  for (const k of Object.keys(renameMap)) delete renameMap[k]
  removedPaths.value = []
  primaryFile.value = ''
  exposureConfirmed.value = false
  error.value = null
  conflictInfo.value = null
}

watch(visible, (open) => {
  if (open && !conflictInfo.value) {
    resetDraft()
  }
})

watch(() => props.headVersion, (v) => {
  if (!conflictInfo.value && !visible.value) {
    baselineVersion.value = v
  }
})

function close(): void {
  if (submitting.value) return
  visible.value = false
}

function onFileInputChange(event: Event): void {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  for (const f of files) {
    selectedFiles.value.push({ path: f.name, file: f })
  }
  input.value = ''
}

function removeSelectedFile(idx: number): void {
  selectedFiles.value.splice(idx, 1)
}

function setRename(src: string, dst: string): void {
  renameMap[src] = dst
}

function toggleRemove(path: string): void {
  if (removedSet.value.has(path)) {
    removedPaths.value = removedPaths.value.filter(p => p !== path)
  } else {
    removedPaths.value = [...removedPaths.value, path]
    delete renameMap[path]
  }
}

function buildPayload(): CreateRevisionRequest {
  const renames: RevisionRenameItem[] = []
  for (const [src, dst] of Object.entries(renameMap)) {
    const trimmed = dst.trim()
    if (!removedSet.value.has(src) && trimmed && trimmed !== src) {
      renames.push({ from: src, to: trimmed })
    }
  }
  const payload: CreateRevisionRequest = {
    base_version: baselineVersion.value,
    expected_version: baselineVersion.value,
    entry_uid: props.entryUid ?? undefined,
    audience_generation: baselineAudienceGen.value,
  }
  if (message.value.trim()) {
    payload.message = message.value.trim()
    payload.change_summary = message.value.trim()
  }
  if (primaryFile.value.trim()) {
    payload.primary_file = primaryFile.value.trim()
    payload.primary_path = primaryFile.value.trim()
  }
  if (renames.length > 0) payload.renames = renames
  if (removedPaths.value.length > 0) payload.remove_paths = [...removedPaths.value]
  if (selectedFiles.value.length > 0) {
    payload.upsert_files = selectedFiles.value.map((item, idx) => ({
      path: item.path.trim() || item.file.name,
      filename: (item.path.trim() || item.file.name).split('/').pop() || item.file.name,
      part: `file_${idx}`,
      file: item.file,
    }))
  }
  return payload
}

async function refreshBaseline(): Promise<void> {
  refreshing.value = true
  try {
    const fresh = await api.getEntry(props.entrySlug)
    if (fresh.head_version != null && fresh.head_version > 0) {
      baselineVersion.value = fresh.head_version
      emit('baseline-refreshed', fresh.head_version)
    }
    if (fresh.audience_generation != null) {
      baselineAudienceGen.value = fresh.audience_generation
    }
    conflictInfo.value = null
    error.value = null
  } catch (err: unknown) {
    error.value = extractApiErrorMessage(err)
  } finally {
    refreshing.value = false
  }
}

async function handleSubmit(): Promise<void> {
  if (!canSubmit.value || submitting.value) return
  submitting.value = true
  error.value = null
  conflictInfo.value = null
  try {
    const payload = buildPayload()
    const result = await api.createRevision(props.entrySlug, payload, {
      ifMatch: baselineVersion.value > 0 ? `"v${baselineVersion.value}"` : undefined,
    })
    emit('published', result)
    resetDraft()
    visible.value = false
  } catch (err: unknown) {
    const resp = (err as { response?: { status?: number; data?: Record<string, unknown> } } | null)?.response
    const status = resp?.status
    if (status === 409 || status === 412 || status === 428) {
      const currentVersionRaw = resp?.data?.current_version ?? (resp?.data?.details as Record<string, unknown> | undefined)?.current_version
      const currentVersion = typeof currentVersionRaw === 'number' ? currentVersionRaw : null
      conflictInfo.value = {
        message: extractApiErrorMessage(err),
        currentVersion,
      }
      // Preserve draft fields (message, selectedFiles, renameMap, removedPaths, primaryFile)
    } else {
      error.value = extractApiErrorMessage(err)
    }
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.pub-rev-overlay { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.5); display: flex; align-items: center; justify-content: center; padding: var(--space-4); z-index: var(--z-modal, 100); }
.pub-rev-dialog { width: min(600px, 100%); max-height: 88vh; background: var(--c-surface); border: 1px solid var(--c-border); border-radius: var(--radius-lg, 10px); display: flex; flex-direction: column; overflow: hidden; box-shadow: 0 16px 40px rgba(0, 0, 0, 0.28); }
.pub-rev-header { display: flex; align-items: flex-start; justify-content: space-between; padding: var(--space-4); border-bottom: 1px solid var(--c-border); }
.pub-rev-title { margin: 0; font-size: 16px; font-weight: 600; color: var(--c-text); }
.pub-rev-subtitle { margin: 4px 0 0; font-size: 12px; color: var(--c-text-secondary); }
.pub-rev-close { background: none; border: none; color: var(--c-text-secondary); font-size: 22px; line-height: 1; cursor: pointer; }
.pub-rev-body { flex: 1; overflow-y: auto; padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.pub-rev-conflict { padding: 10px 12px; border: 1px solid var(--c-warning); border-radius: var(--radius-md); background: var(--c-warning-surface); color: var(--c-warning); display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.pub-rev-conflict-text { margin: 0; font-size: 12px; }
.pub-rev-refresh-btn { padding: 4px 10px; border: 1px solid var(--c-warning); border-radius: 4px; background: var(--c-surface); color: var(--c-warning); font-size: 12px; font-weight: 600; cursor: pointer; }
.pub-rev-error { padding: 10px 12px; border-radius: var(--radius-md); background: var(--c-error-surface); color: var(--c-error); font-size: 12px; }
.pub-rev-field { display: flex; flex-direction: column; gap: 6px; font-size: 12px; color: var(--c-text-secondary); }
.pub-rev-input, .pub-rev-path-input { padding: 6px 10px; border: 1px solid var(--c-border); border-radius: var(--radius-sm); background: var(--c-surface-lower); color: var(--c-text); font-size: 12px; }
.pub-rev-file-input { font-size: 12px; color: var(--c-text); }
.pub-rev-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.pub-rev-item { display: flex; align-items: center; gap: 8px; padding: 6px 8px; border: 1px solid var(--c-border); border-radius: 4px; background: var(--c-surface-lower); }
.pub-rev-item.removed .pub-rev-existing-name { text-decoration: line-through; color: var(--c-text-tertiary); }
.pub-rev-existing-name { flex: 1; font-family: var(--font-mono); font-size: 11px; color: var(--c-text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pub-rev-path-input { flex: 1; min-width: 120px; }
.pub-rev-chip-btn { padding: 3px 8px; border: 1px solid var(--c-border); border-radius: 4px; background: var(--c-surface); color: var(--c-text-secondary); font-size: 11px; cursor: pointer; }
.pub-rev-chip-btn.active { border-color: var(--c-warning); color: var(--c-warning); }
.pub-rev-exposure { padding: 10px 12px; border: 1px solid var(--c-warning); border-radius: var(--radius-md); background: var(--c-warning-surface); font-size: 12px; color: var(--c-text); }
.pub-rev-exposure-label { display: flex; align-items: flex-start; gap: 8px; cursor: pointer; }
.pub-rev-footer { display: flex; justify-content: flex-end; gap: 8px; padding: var(--space-3) var(--space-4); border-top: 1px solid var(--c-border); }
.pub-rev-cancel { padding: 6px 14px; border: 1px solid var(--c-border); border-radius: var(--radius-md); background: transparent; color: var(--c-text-secondary); font-size: 13px; cursor: pointer; }
.pub-rev-submit { padding: 6px 16px; border: none; border-radius: var(--radius-md); background: var(--c-accent); color: var(--text-on-accent); font-size: 13px; font-weight: 600; cursor: pointer; }
.pub-rev-submit:disabled { opacity: 0.55; cursor: not-allowed; }
</style>
