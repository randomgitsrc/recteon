<template>
  <div
    class="origin-filter-panel"
    data-testid="origin-filter-bar"
    role="region"
    aria-label="Origin filters"
  >
    <div class="filter-field">
      <label class="filter-field-label" for="explore-origin-client">Client</label>
      <select
        id="explore-origin-client"
        :value="currentClientType"
        class="origin-filter-select"
        data-testid="origin-filter-client"
        aria-label="Filter by client type"
        @change="onClientTypeChange"
      >
        <option value="">All clients</option>
        <option
          v-for="item in clientOptions"
          :key="item.value"
          :value="item.value"
        >{{ item.label }}</option>
        <option
          v-if="showUnknownClient"
          value="__unknown__"
        >{{ unknownClientLabel }}</option>
      </select>
    </div>

    <div class="filter-field">
      <label class="filter-field-label" for="explore-origin-agent">Agent</label>
      <input
        id="explore-origin-agent"
        :value="originAgentInput"
        class="origin-filter-input"
        data-testid="origin-filter-agent"
        type="text"
        list="explore-agent-options"
        placeholder="Any agent..."
        aria-label="Filter by agent key"
        @input="emit('update:originAgentInput', ($event.target as HTMLInputElement).value)"
        @keydown.enter="emit('apply-origin')"
        @blur="emit('apply-origin')"
      />
      <datalist id="explore-agent-options">
        <option
          v-for="item in originOptions.agents"
          :key="item.value"
          :value="item.value"
        >{{ item.value }} ({{ item.count }})</option>
      </datalist>
    </div>

    <div class="filter-field">
      <label class="filter-field-label" for="explore-origin-auth">Auth</label>
      <select
        id="explore-origin-auth"
        :value="currentAuthType"
        class="origin-filter-select"
        data-testid="origin-filter-auth"
        aria-label="Filter by auth type"
        @change="onAuthTypeChange"
      >
        <option value="">All auth</option>
        <option
          v-for="item in authOptions"
          :key="item.value"
          :value="item.value"
        >{{ item.label }}</option>
      </select>
    </div>

    <button
      v-if="hasOriginFilter"
      type="button"
      class="filter-panel-reset"
      data-testid="origin-filter-reset"
      @click="emit('reset-origin')"
    >Clear origin</button>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { OriginFilterOptions } from '@/types'

const props = defineProps<{
  originOptions: OriginFilterOptions
  originAgentInput: string
  currentClientType: string
  currentAuthType: string
  hasOriginFilter: boolean
}>()

const emit = defineEmits<{
  'update:originAgentInput': [value: string]
  'update:currentClientType': [value: string]
  'update:currentAuthType': [value: string]
  'apply-origin': []
  'reset-origin': []
}>()

const AUTH_LABELS: Record<string, string> = {
  oauth: 'OAuth',
  api_key: 'API Key',
  session: 'Session',
}

function formatAuthLabel(value: string): string {
  return AUTH_LABELS[value] ?? value
}

const clientOptions = computed(() => {
  const items = props.originOptions.clients.map((item) => ({
    value: item.value,
    label: `${item.value} (${item.count})`,
  }))
  if (
    props.currentClientType
    && props.currentClientType !== '__unknown__'
    && !items.some((item) => item.value === props.currentClientType)
  ) {
    items.unshift({ value: props.currentClientType, label: props.currentClientType })
  }
  return items
})

const showUnknownClient = computed(
  () => props.originOptions.unknownClientCount > 0 || props.currentClientType === '__unknown__',
)

const unknownClientLabel = computed(() =>
  props.originOptions.unknownClientCount > 0
    ? `Unknown / Legacy (${props.originOptions.unknownClientCount})`
    : 'Unknown / Legacy',
)

const authOptions = computed(() => {
  const items = props.originOptions.authTypes.map((item) => ({
    value: item.value,
    label: `${formatAuthLabel(item.value)} (${item.count})`,
  }))
  if (
    props.currentAuthType
    && !items.some((item) => item.value === props.currentAuthType)
  ) {
    items.unshift({
      value: props.currentAuthType,
      label: formatAuthLabel(props.currentAuthType),
    })
  }
  return items
})

function onClientTypeChange(event: Event) {
  emit('update:currentClientType', (event.target as HTMLSelectElement).value)
  emit('apply-origin')
}

function onAuthTypeChange(event: Event) {
  emit('update:currentAuthType', (event.target as HTMLSelectElement).value)
  emit('apply-origin')
}
</script>

<style scoped>
.origin-filter-panel {
  display: flex;
  align-items: flex-end;
  gap: var(--space-3);
  flex-wrap: wrap;
  padding: var(--space-3) var(--space-4);
  background: var(--c-surface);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-lg, 12px);
}

.filter-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 140px;
  flex: 1 1 150px;
  max-width: 220px;
}

.filter-field-label {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.03em;
  text-transform: uppercase;
  color: var(--c-text-tertiary);
}

.origin-filter-input,
.origin-filter-select {
  height: 36px;
  padding: 0 var(--space-2);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-bg);
  color: var(--c-text);
  font-size: var(--font-sm);
  width: 100%;
  transition: border-color var(--transition-fast);
}

.origin-filter-input:focus,
.origin-filter-select:focus {
  outline: none;
  border-color: var(--c-accent);
}

.filter-panel-reset {
  height: 36px;
  padding: 0 var(--space-3);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--c-text-secondary);
  font-size: var(--font-xs);
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  transition: all var(--transition-fast);
}

.filter-panel-reset:hover {
  border-color: var(--c-accent);
  color: var(--c-accent);
}

@media (max-width: 640px) {
  .origin-filter-panel {
    padding: var(--space-3);
  }
  .filter-field {
    max-width: none;
    flex: 1 1 100%;
  }
  .filter-panel-reset {
    width: 100%;
  }
}
</style>
