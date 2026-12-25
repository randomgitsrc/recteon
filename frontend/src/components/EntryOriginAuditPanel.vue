<template>
  <Teleport to="body">
    <div
      v-if="open && origin !== undefined"
      class="origin-audit-backdrop"
      data-testid="origin-audit-backdrop"
      @click.self="close"
    >
      <div
        class="origin-audit-modal"
        data-testid="origin-audit-panel"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="titleId"
      >
        <div class="origin-audit-modal-header">
          <div class="origin-audit-header-left">
            <h2 :id="titleId" class="origin-audit-title">Origin &amp; Audit Timeline</h2>
            <span class="origin-audit-chip" data-testid="origin-summary-chip">{{ createdByLabel }}</span>
          </div>
          <button
            type="button"
            class="origin-audit-close-btn"
            aria-label="Close Origin & Audit Timeline"
            data-testid="origin-audit-close-btn"
            @click="close"
          >
            <XIcon :size="18" />
          </button>
        </div>

        <div class="origin-audit-body">
          <div class="origin-grid">
            <div class="origin-item">
              <span class="origin-label">Created by</span>
              <span class="origin-value" data-testid="origin-created-by">{{ createdByLabel }}</span>
              <span v-if="createdMeta" class="origin-sub">{{ createdMeta }}</span>
            </div>
            <div class="origin-item">
              <span class="origin-label">Updated by</span>
              <span class="origin-value" data-testid="origin-updated-by">{{ updatedByLabel }}</span>
              <span v-if="updatedMeta" class="origin-sub">{{ updatedMeta }}</span>
            </div>
          </div>

          <div
            v-if="hasDeclaredContext"
            class="declared-context-box"
            data-testid="origin-declared-context"
          >
            <span class="declared-context-badge">Unverified declared context</span>
            <pre class="declared-context-pre">{{ formattedDeclaredContext }}</pre>
          </div>

          <div class="audit-section">
            <div class="audit-header">
              <span class="audit-title">Audit events</span>
              <button
                type="button"
                class="audit-refresh-btn"
                data-testid="audit-load-btn"
                :disabled="auditLoading"
                @click="loadAuditEvents"
              >
                {{ auditLoading ? 'Loading…' : auditLoaded ? 'Refresh' : 'Load timeline' }}
              </button>
            </div>
            <p v-if="auditError" class="audit-error">{{ auditError }}</p>
            <p v-else-if="auditLoading && auditEvents.length === 0" class="audit-empty">
              Loading audit events…
            </p>
            <p v-else-if="auditLoaded && auditEvents.length === 0" class="audit-empty">
              No audit events recorded yet.
            </p>
            <ul v-else-if="auditEvents.length > 0" class="audit-list" data-testid="audit-event-list">
              <li v-for="event in auditEvents" :key="event.id" class="audit-event">
                <span class="audit-action">{{ event.action }}</span>
                <span class="audit-actor">{{ formatEventActor(event) }}</span>
                <span v-if="event.mcp_tool_name" class="audit-tool">{{ event.mcp_tool_name }}</span>
                <span class="audit-time">{{ formatRelativeTime(event.created_at) }}</span>
              </li>
            </ul>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { X as XIcon } from 'lucide-vue-next'
import { api } from '@/api/client'
import type { EntryAuditEvent, EntryOrigin, OriginActor, OriginSummary } from '@/types'
import { formatOriginLabel, formatRelativeTime } from '@/utils/origin'

const props = withDefaults(defineProps<{
  open?: boolean
  slug: string
  origin?: EntryOrigin | OriginSummary | null
  initialAuditEvents?: EntryAuditEvent[]
}>(), {
  open: false,
})

const emit = defineEmits<{
  'update:open': [value: boolean]
}>()

const titleId = computed(() => `origin-audit-title-${props.slug || 'entry'}`)

const auditEvents = ref<EntryAuditEvent[]>(props.initialAuditEvents ?? [])
const auditLoading = ref(false)
const auditLoaded = ref(Array.isArray(props.initialAuditEvents))
const auditError = ref('')

watch(
  () => [props.slug, props.initialAuditEvents] as const,
  ([, initial]) => {
    auditEvents.value = initial ?? []
    auditLoaded.value = Array.isArray(initial)
    auditError.value = ''
  },
)

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen && !auditLoaded.value && !auditLoading.value) {
      void loadAuditEvents()
    }
  },
)

const createdActor = computed<OriginActor | OriginSummary | null>(() => {
  if (!props.origin) return null
  return 'created_by' in props.origin
    ? props.origin.created_by ?? null
    : (props.origin as OriginActor | OriginSummary)
})

const updatedActor = computed(() => {
  if (!props.origin) return null
  return 'updated_by' in props.origin ? props.origin.updated_by ?? null : null
})

function formatMeta(actor: OriginActor | OriginSummary | null): string {
  if (!actor) return ''
  return [actor.auth_type, actor.client_type].filter(Boolean).join(' · ')
}

const createdByLabel = computed(() => formatOriginLabel(createdActor.value))
const updatedByLabel = computed(() =>
  updatedActor.value ? formatOriginLabel(updatedActor.value) : '—',
)
const createdMeta = computed(() => formatMeta(createdActor.value))
const updatedMeta = computed(() => formatMeta(updatedActor.value))

const hasDeclaredContext = computed(() => {
  if (!props.origin || !('declared_context' in props.origin)) return false
  const ctx = props.origin.declared_context
  return ctx !== null && ctx !== undefined && Object.keys(ctx).length > 0
})

const formattedDeclaredContext = computed(() => {
  if (!hasDeclaredContext.value || !props.origin || !('declared_context' in props.origin)) return ''
  return JSON.stringify(props.origin.declared_context, null, 2)
})

function formatEventActor(event: EntryAuditEvent): string {
  const parts: string[] = []
  const snap = event.actor_snapshot
  if (snap?.display_label) parts.push(snap.display_label)
  else if (snap?.agent_key) parts.push(snap.agent_key)
  else if (snap?.client_type) parts.push(snap.client_type)
  if (event.actor_auth_type) parts.push(event.actor_auth_type)
  return parts.length > 0 ? parts.join(' · ') : 'Legacy / Unknown'
}

async function loadAuditEvents(): Promise<void> {
  if (!props.slug || auditLoading.value) return
  auditLoading.value = true
  auditError.value = ''
  try {
    const detailed = await api.getEntry(props.slug, undefined, true)
    auditEvents.value = detailed.auditEvents ?? []
    auditLoaded.value = true
  } catch (err) {
    auditError.value = err instanceof Error ? err.message : 'Failed to load audit events'
  } finally {
    auditLoading.value = false
  }
}

function close(): void {
  emit('update:open', false)
}

function onKeydown(e: KeyboardEvent): void {
  if (e.key === 'Escape' && props.open) {
    close()
  }
}

onMounted(() => {
  document.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
})
</script>

<style scoped>
.origin-audit-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.5);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: var(--z-modal-backdrop);
  padding: var(--space-4);
}

.origin-audit-modal {
  width: 100%;
  max-width: 560px;
  max-height: 82vh;
  display: flex;
  flex-direction: column;
  background: var(--c-surface);
  border: 1px solid var(--c-border-strong);
  border-radius: 12px;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.24);
  overflow: hidden;
}

.origin-audit-modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  padding: var(--space-3) var(--space-4);
  border-bottom: 1px solid var(--c-border);
  flex-shrink: 0;
}

.origin-audit-header-left {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  min-width: 0;
  flex-wrap: wrap;
}

.origin-audit-title {
  margin: 0;
  font-size: var(--font-md);
  font-weight: 600;
  color: var(--c-text);
}

.origin-audit-chip {
  font-size: 11px;
  font-family: var(--font-mono);
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--c-surface-lower);
  border: 1px solid var(--c-border);
  color: var(--c-text-secondary);
}

.origin-audit-close-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--c-text-secondary);
  cursor: pointer;
  flex-shrink: 0;
}

.origin-audit-close-btn:hover {
  background: var(--c-surface-lower);
  color: var(--c-text);
}

.origin-audit-body {
  padding: var(--space-4);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  overflow-y: auto;
}

.origin-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: var(--space-3);
}

.origin-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  background: var(--c-surface-lower);
  border: 1px solid var(--c-border);
}

.origin-label {
  font-size: var(--font-xs);
  color: var(--c-text-tertiary);
}

.origin-value {
  font-size: var(--font-sm);
  font-weight: 600;
  color: var(--c-text);
  word-break: break-word;
}

.origin-sub {
  font-size: 11px;
  font-family: var(--font-mono);
  color: var(--c-text-secondary);
}

.declared-context-box {
  border: 1px dashed var(--c-border-strong);
  border-radius: var(--radius-sm);
  padding: var(--space-2) var(--space-3);
  background: var(--c-surface-lower);
}

.declared-context-badge {
  display: inline-block;
  font-size: 11px;
  font-weight: 600;
  color: var(--c-text-secondary);
  margin-bottom: var(--space-1);
}

.declared-context-pre {
  margin: 0;
  font-size: 11px;
  font-family: var(--font-mono);
  color: var(--c-text-secondary);
  white-space: pre-wrap;
  word-break: break-word;
}

.audit-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--space-2);
}

.audit-title {
  font-size: var(--font-xs);
  font-weight: 600;
  color: var(--c-text-secondary);
}

.audit-refresh-btn {
  padding: 2px 8px;
  font-size: 11px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-sm);
  background: var(--c-surface);
  color: var(--c-text);
  cursor: pointer;
}

.audit-refresh-btn:disabled {
  opacity: 0.6;
  cursor: default;
}

.audit-empty,
.audit-error {
  margin: 0;
  font-size: var(--font-xs);
  color: var(--c-text-tertiary);
}

.audit-error {
  color: var(--c-error);
}

.audit-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.audit-event {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--font-xs);
  color: var(--c-text-secondary);
  padding: 6px 8px;
  border-radius: var(--radius-sm);
  background: var(--c-surface-lower);
}

.audit-action {
  font-family: var(--font-mono);
  font-weight: 600;
  color: var(--c-text);
}

.audit-tool {
  font-family: var(--font-mono);
  font-size: 11px;
  padding: 0 4px;
  border-radius: 3px;
  background: var(--c-surface);
  border: 1px solid var(--c-border);
}

.audit-time {
  margin-left: auto;
  color: var(--c-text-tertiary);
}

@media (max-width: 640px) {
  .origin-audit-backdrop {
    align-items: flex-end;
    padding: 0;
  }

  .origin-audit-modal {
    max-width: 100%;
    max-height: 78vh;
    border-radius: 16px 16px 0 0;
    border-bottom: none;
    padding-bottom: env(safe-area-inset-bottom, 0px);
  }
}
</style>
