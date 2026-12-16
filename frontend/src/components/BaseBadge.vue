<template>
  <span class="base-badge" :class="`badge-${status}`">{{ label }}</span>
</template>

<script setup lang="ts">
const props = withDefaults(defineProps<{
  status?: 'public' | 'private' | 'shared' | 'archived' | 'expired' | 'disabled' | 'admin' | 'team'
  label?: string
}>(), {
  status: 'public',
  label: '',
})

const labelMap: Record<string, string> = {
  disabled: 'disabled',
  admin: 'admin',
  team: '仅团队可见',
}
const label = props.label || labelMap[props.status] || props.status
</script>

<style scoped>
.base-badge {
  display: inline-flex;
  align-items: center;
  border-radius: 6px;
  padding: 3px 8px;
  font-size: var(--font-xs);
  font-family: var(--font-sans);
  text-transform: capitalize;
}

.badge-public {
  background: var(--c-badge-public-bg);
  color: var(--c-text-secondary);
}

.badge-private {
  background: var(--c-badge-private-bg);
  color: var(--c-text-secondary);
}

.badge-shared {
  background: var(--c-badge-shared-bg);
  color: var(--c-text-secondary);
}

.badge-archived {
  background: var(--c-badge-archived-bg);
  color: var(--c-text-tertiary);
}

.badge-expired {
  background: var(--c-badge-expired-bg);
  color: var(--c-warning);
}

.badge-disabled {
  background: var(--c-badge-archived-bg);
  color: var(--c-text-tertiary);
}

.badge-admin {
  background: var(--c-badge-shared-bg);
  color: var(--c-text-secondary);
}

.badge-team {
  background: var(--c-badge-shared-bg);
  color: var(--c-text-secondary);
}
</style>
