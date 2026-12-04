<template>
  <section class="quota-panel" data-testid="quota-usage-panel" aria-label="配额用量">
    <div class="quota-header">
      <div class="quota-title-group">
        <span class="quota-dot" :class="{ warn: hasWarning, exceeded: hasExceeded }"></span>
        <h2 class="quota-title">配额用量</h2>
        <span v-if="hasExceeded" class="quota-pill pill-exceeded">已达上限</span>
        <span v-else-if="hasWarning" class="quota-pill pill-warn">接近上限</span>
      </div>
      <button
        type="button"
        class="quota-refresh"
        data-testid="quota-refresh-btn"
        :disabled="loading"
        @click="fetchQuota"
      >
        {{ loading ? '刷新中…' : '刷新' }}
      </button>
    </div>

    <div v-if="loading && !quota" class="quota-state">正在加载配额…</div>
    <div v-else-if="error && !quota" class="quota-state quota-error">{{ error }}</div>
    <div v-else-if="metrics.length" class="quota-grid">
      <div
        v-for="item in metrics"
        :key="item.key"
        class="quota-card"
        :data-testid="`quota-item-${item.key}`"
      >
        <div class="quota-row">
          <span class="quota-label">{{ item.label }}</span>
          <span class="quota-numbers">
            <strong>{{ item.usedDisplay }}</strong>
            <span class="quota-sep">/</span>
            <span>{{ item.maxDisplay }}</span>
          </span>
        </div>
        <div class="quota-bar-track" role="progressbar" :aria-valuenow="item.percent" aria-valuemin="0" aria-valuemax="100">
          <div
            class="quota-bar-fill"
            :class="`status-${item.status}`"
            :style="{ width: item.unlimited ? '0%' : `${item.percent}%` }"
          ></div>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted } from 'vue'
import { useQuotaUsage } from '@/composables/useQuotaUsage'

const { quota, loading, error, metrics, hasWarning, hasExceeded, fetchQuota } = useQuotaUsage()

defineExpose({ refresh: fetchQuota })

onMounted(() => {
  fetchQuota()
})
</script>

<style scoped>
.quota-panel {
  border: 1px solid var(--c-border);
  border-radius: var(--radius-lg, 12px);
  background: var(--c-surface);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.quota-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.quota-title-group {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.quota-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--c-accent);
}

.quota-dot.warn {
  background: var(--c-warning, #f59e0b);
}

.quota-dot.exceeded {
  background: var(--c-error, #ef4444);
}

.quota-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.02em;
  color: var(--c-text);
}

.quota-pill {
  font-family: var(--font-mono);
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 999px;
}

.pill-warn {
  background: rgba(245, 158, 11, 0.14);
  color: var(--c-warning, #f59e0b);
}

.pill-exceeded {
  background: rgba(239, 68, 68, 0.14);
  color: var(--c-error, #ef4444);
}

.quota-refresh {
  height: 26px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--c-border-strong);
  background: transparent;
  color: var(--c-text-secondary);
  font-family: var(--font-mono);
  font-size: 11px;
  cursor: pointer;
}

.quota-refresh:hover:not(:disabled) {
  color: var(--c-text);
  border-color: var(--c-accent);
}

.quota-refresh:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.quota-state {
  font-size: 12px;
  color: var(--c-text-tertiary);
}

.quota-error {
  color: var(--c-error, #ef4444);
}

.quota-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
}

.quota-card {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--c-border);
  background: var(--c-surface-lower);
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.quota-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.quota-label {
  font-size: 12px;
  color: var(--c-text-secondary);
}

.quota-numbers {
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--c-text-tertiary);
}

.quota-numbers strong {
  color: var(--c-text);
  font-weight: 600;
}

.quota-sep {
  margin: 0 2px;
}

.quota-bar-track {
  height: 5px;
  border-radius: 999px;
  background: var(--c-border);
  overflow: hidden;
}

.quota-bar-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 0.2s ease;
}

.quota-bar-fill.status-ok {
  background: var(--c-accent);
}

.quota-bar-fill.status-warning {
  background: var(--c-warning, #f59e0b);
}

.quota-bar-fill.status-exceeded {
  background: var(--c-error, #ef4444);
}

@media (max-width: 640px) {
  .quota-grid {
    grid-template-columns: 1fr;
  }
}
</style>
