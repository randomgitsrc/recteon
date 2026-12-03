<template>
  <div data-testid="authorized-apps-content" class="authorized-apps-tab">
    <div class="page-title-bar">
      <h1 class="page-title">Authorized Apps</h1>
    </div>

    <div v-if="loading" class="loading-state">
      <span>Loading...</span>
    </div>

    <div v-else-if="loadError" class="error-state">
      <p class="error-message">{{ loadError }}</p>
      <BaseButton
        data-testid="authorized-apps-retry"
        variant="secondary"
        @click="loadGrants"
      >
        Retry
      </BaseButton>
    </div>

    <EmptyState
      v-else-if="grants.length === 0"
      data-testid="authorized-apps-empty"
      icon="Database"
      heading="No authorized apps yet"
      description="Applications you approve will appear here, and you can revoke access at any time."
    />

    <template v-else>
      <div v-if="revokeError" class="revoke-error" data-testid="authorized-apps-retry" role="alert">
        <p class="error-message">{{ revokeError }}</p>
        <BaseButton variant="secondary" size="small" @click="retryRevoke">
          Retry
        </BaseButton>
      </div>

      <div class="grant-list">
        <div
          v-for="grant in grants"
          :key="grant.grant_id"
          :data-testid="`authorized-app-${grant.grant_id}`"
          class="grant-card"
        >
          <div class="grant-info">
            <div :data-testid="`authorized-app-${grant.grant_id}-name`" class="grant-name">
              {{ grant.client_name || grant.client_id }}
            </div>
            <div :data-testid="`authorized-app-${grant.grant_id}-scope`" class="grant-scope">
              {{ formatScopes(grant.scopes) }}
            </div>
            <div :data-testid="`authorized-app-${grant.grant_id}-created`" class="grant-created">
              <TimeDisplay :date-str="grant.created_at" />
            </div>
          </div>
          <div class="grant-actions">
            <BaseButton
              :data-testid="`revoke-grant-${grant.grant_id}`"
              class="revoke-btn"
              variant="secondary"
              :disabled="revokingId === grant.grant_id"
              @click="askRevoke(grant)"
            >
              Revoke
            </BaseButton>
          </div>
        </div>
      </div>
    </template>

    <ConfirmDialog
      v-model:visible="showRevokeConfirm"
      title="Revoke Access"
      :message="revokeMessage"
      confirm-label="Revoke"
      variant="destructive"
      @confirm="handleRevoke"
      @cancel="cancelRevoke"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { listGrants, revokeGrant } from '@/api/oauth'
import { useToast } from '@/composables/useToast'
import BaseButton from '@/components/BaseButton.vue'
import EmptyState from '@/components/EmptyState.vue'
import TimeDisplay from '@/components/TimeDisplay.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'

interface Grant {
  grant_id: string
  client_id: string
  client_name: string
  scopes: string[]
  created_at: string
}

const toast = useToast()

const grants = ref<Grant[]>([])
const loading = ref(true)
const loadError = ref<string | null>(null)
const revokeError = ref<string | null>(null)

const showRevokeConfirm = ref(false)
const revokeTarget = ref<Grant | null>(null)
const revokingId = ref<string | null>(null)

const revokeMessage = computed(() =>
  revokeTarget.value
    ? `Revoking access for "${revokeTarget.value.client_name || revokeTarget.value.client_id}" will invalidate its tokens. You can authorize it again later.`
    : ''
)

onMounted(() => {
  loadGrants()
})

async function loadGrants() {
  loading.value = true
  loadError.value = null
  revokeError.value = null
  try {
    grants.value = await listGrants()
  } catch (err: any) {
    loadError.value = err?.response?.data?.error?.message || 'Failed to load authorized apps'
  } finally {
    loading.value = false
  }
}

function formatScopes(scopes: string[] | undefined): string {
  return Array.isArray(scopes) && scopes.length > 0 ? scopes.join(' · ') : '—'
}

function askRevoke(grant: Grant) {
  revokeTarget.value = grant
  showRevokeConfirm.value = true
}

function cancelRevoke() {
  revokeTarget.value = null
}

async function handleRevoke() {
  const target = revokeTarget.value
  if (!target) return

  revokingId.value = target.grant_id
  revokeError.value = null
  try {
    await revokeGrant(target.grant_id)
    grants.value = grants.value.filter(g => g.grant_id !== target.grant_id)
    toast.show(`Revoked access for "${target.client_name || target.client_id}"`, 'success')
  } catch (err: any) {
    const message =
      err?.response?.data?.error?.message ||
      'Failed to revoke access. The app is still authorized — try again.'
    revokeError.value = message
    toast.show(message, 'error')
  } finally {
    revokingId.value = null
    revokeTarget.value = null
  }
}

async function retryRevoke() {
  if (revokeTarget.value) {
    await handleRevoke()
    return
  }
  revokeError.value = null
  await loadGrants()
}
</script>

<style scoped>
.authorized-apps-tab { }

.page-title-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  margin-bottom: var(--space-4);
}

.page-title {
  font-size: 24px;
  font-weight: 600;
  color: var(--c-text);
  margin: 0;
}

.loading-state {
  text-align: center;
  padding: var(--space-7);
  color: var(--c-text-secondary);
}

.error-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-3);
  text-align: center;
  padding: var(--space-7);
  color: var(--c-error);
}

.error-message {
  margin: 0;
  font-size: var(--font-sm);
}

.revoke-error {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  margin-bottom: var(--space-3);
  background: var(--c-surface);
  border: 1px solid var(--c-error);
  border-radius: var(--radius-md);
  color: var(--c-error);
}

.grant-list { display: flex; flex-direction: column; gap: var(--space-3); }

.grant-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  padding: var(--space-3) var(--space-4);
  background: var(--c-surface);
  border: 1px solid var(--c-border-strong);
  border-radius: 14px;
  gap: var(--space-3);
}

.grant-info { display: flex; flex-direction: column; gap: 2px; min-width: 0; }

.grant-name {
  font-size: 18px;
  font-weight: 600;
  color: var(--c-text);
}

.grant-scope {
  font-size: var(--font-md);
  color: var(--c-text-secondary);
}

.grant-created {
  font-family: var(--font-mono);
  font-size: var(--font-xs);
  color: var(--c-text-secondary);
}

.grant-actions { display: flex; align-items: center; }

.authorized-apps-tab .revoke-btn { color: var(--c-error); }

@media (max-width: 640px) {
  .revoke-btn { min-height: 44px; }
  .grant-card { align-items: flex-start; }
  .grant-actions { width: 100%; justify-content: flex-end; }
}
</style>
