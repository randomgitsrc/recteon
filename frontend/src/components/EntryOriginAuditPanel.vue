<template>
  <section v-if="origin !== undefined" class="origin-audit-panel" data-testid="origin-audit-panel">
    <details class="origin-audit-details" @toggle="onToggle">
      <summary class="origin-audit-summary">
        <span class="origin-audit-title">Origin &amp; Audit Timeline</span>
        <span class="origin-audit-chip" data-testid="origin-summary-chip">{{ createdByLabel }}</span>
      </summary>

      <div class="origin-audit-body">
        <div class="origin-grid">
          <div class="origin-item">
            <span class="origin-label">Created by</span>
            <span class="origin-value" data-testid="origin-created-by">{{ createdByLabel }}</span>
            <span v-if="createdActor?.auth_type || createdActor?.client_type" class="origin-sub">
              {{ [createdActor?.auth_type, createdActor?.client_type].filter(Boolean).join(' · ') }}
            </span>
          </div>
          <div class="origin-item">
            <span class="origin-label">Updated by</span>
            <span class="origin-value" data-testid="origin-updated-by">{{ updatedByLabel }}</span>
            <span v-if="updatedActor?.auth_type || updatedActor?.client_type" class="origin-sub">
              {{ [updatedActor?.auth_type, updatedActor?.client_type].filter(Boolean).join(' · ') }}
            </span>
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
    </details>
  </section>
</template>

<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { api } from '@/api/client'
import type { EntryAuditEvent, EntryOrigin, OriginActor, OriginSummary } from '@/types'
import { formatOriginLabel, formatRelativeTime } from '@/utils/origin'

const props = defineProps<{
  slug: string
  origin?: EntryOrigin | OriginSummary | null
  initialAuditEvents?: EntryAuditEvent[]
}>()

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

const createdByLabel = computed(() => formatOriginLabel(createdActor.value))
const updatedByLabel = computed(() =>
  updatedActor.value ? formatOriginLabel(updatedActor.value) : '—',
)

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

function onToggle(event: Event): void {
  const target = event.target as HTMLDetailsElement | null
  if (target?.open && !auditLoaded.value && !auditLoading.value) {
    void loadAuditEvents()
  }
}
</script>

<style scoped>
.origin-audit-panel {
  max-width: 1120px;
  width: 100%;
  margin: var(--space-3) auto;
  padding: 0 var(--space-4);
}

.origin-audit-details {
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface);
  padding: var(--space-2) var(--space-3);
}

.origin-audit-summary {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  cursor: pointer;
  font-size: var(--font-sm);
  font-weight: 600;
  color: var(--c-text);
  list-style: none;
}

.origin-audit-summary::-webkit-details-marker {
  display: none;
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

.origin-audit-body {
  margin-top: var(--space-3);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.origin-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: var(--space-3);
}

.origin-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.origin-label {
  font-size: var(--font-xs);
  color: var(--c-text-tertiary);
}

.origin-value {
  font-size: var(--font-sm);
  font-weight: 600;
  color: var(--c-text);
}

.origin-sub {
  font-size: 11px;
  font-family: var(--font-mono);
  color: var(--c-text-secondary);
}

.declared-context-box {
  border: 1px dashed var(--c-border-strong);
  border-radius: var(--radius-sm);
  padding: var(--space-2);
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
  padding: 4px 6px;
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
</style>
