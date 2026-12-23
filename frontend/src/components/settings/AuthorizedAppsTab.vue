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
          <div class="grant-top">
            <div class="grant-info">
              <div :data-testid="`authorized-app-${grant.grant_id}-name`" class="grant-name">
                {{ grant.display_label || grant.client_name || grant.client_id }}
              </div>
              <div class="grant-badges">
                <span v-if="grant.agent_key" class="meta-pill meta-pill--mono">{{ grant.agent_key }}</span>
                <span v-if="grant.client_type" class="meta-pill">{{ grant.client_type }}</span>
                <span class="meta-pill">delete: {{ grant.delete_policy || 'any' }}</span>
                <span v-if="grant.default_visibility" class="meta-pill">vis: {{ grant.default_visibility }}</span>
                <span v-if="(grant.default_team_slug || grant.default_team_id != null) && grant.default_visibility !== 'private' && grant.default_visibility !== 'public'" class="meta-pill">team: {{ formatTeamLabel(grant.default_team_slug ?? grant.default_team_id!) }}</span>
              </div>
              <div :data-testid="`authorized-app-${grant.grant_id}-scope`" class="grant-scope">
                {{ formatScopes(grant.scopes) }}
              </div>
              <div class="grant-meta-line">
                <span>{{ grant.last_used_at ? `Last used ${formatRelativeTime(grant.last_used_at)}` : 'Never used' }}</span>
                <span v-if="grant.last_tool_name">· Tool: <code>{{ grant.last_tool_name }}</code></span>
                <span v-if="grant.stats">
                  · 7d: {{ grant.stats.created_7d }} created · 30d: {{ grant.stats.created_30d }}c / {{ grant.stats.updated_30d }}u / {{ grant.stats.deleted_30d }}d
                </span>
              </div>
              <div :data-testid="`authorized-app-${grant.grant_id}-created`" class="grant-created">
                <TimeDisplay :date-str="grant.created_at" />
              </div>
            </div>
            <div class="grant-actions">
              <BaseButton
                variant="secondary"
                size="small"
                :data-testid="`view-grant-entries-${grant.grant_id}`"
                @click="viewEntries(grant)"
              >
                Entries
              </BaseButton>
              <BaseButton
                variant="secondary"
                size="small"
                :data-testid="`edit-grant-${grant.grant_id}`"
                @click="toggleEdit(grant)"
              >
                {{ editingId === grant.grant_id ? 'Cancel' : 'Edit' }}
              </BaseButton>
              <BaseButton
                :data-testid="`revoke-grant-${grant.grant_id}`"
                class="revoke-btn"
                variant="secondary"
                size="small"
                :disabled="revokingId === grant.grant_id"
                @click="askRevoke(grant)"
              >
                Revoke
              </BaseButton>
            </div>
          </div>

          <form
            v-if="editingId === grant.grant_id"
            class="grant-edit-form"
            :data-testid="`edit-grant-form-${grant.grant_id}`"
            @submit.prevent="saveEdit(grant)"
          >
            <div class="edit-grid">
              <label class="edit-field">
                <span>Display Label</span>
                <input v-model="editForm.display_label" type="text" maxlength="120" />
              </label>
              <label class="edit-field">
                <span>Agent Key</span>
                <input v-model="editForm.agent_key" type="text" maxlength="64" placeholder="lowercase-slug" />
              </label>
              <label class="edit-field">
                <span>Client Type</span>
                <input v-model="editForm.client_type" type="text" maxlength="64" placeholder="e.g. gemini, opencode" />
              </label>
              <label class="edit-field">
                <span>Default Visibility</span>
                <select v-model="editForm.default_visibility">
                  <option value="">Account default (Current default)</option>
                  <option value="private">Private (Recommended)</option>
                  <option value="team" :disabled="availableTeams.length === 0">
                    {{ availableTeams.length === 0 ? 'Team (No teams yet)' : 'Team' }}
                  </option>
                  <option value="public">Public</option>
                </select>
              </label>
              <label v-if="editForm.default_visibility === 'team'" class="edit-field">
                <span>Default Team</span>
                <select v-model="editForm.default_team_id">
                  <option value="">Select a team…</option>
                  <option v-for="team in availableTeams" :key="team.slug" :value="team.slug">
                    {{ team.name }}
                  </option>
                </select>
              </label>
              <label class="edit-field">
                <span>Delete Policy</span>
                <select v-model="editForm.delete_policy">
                  <option value="any">Any (Current default)</option>
                  <option value="own_only">Own entries only (Recommended)</option>
                  <option value="disabled">Disabled</option>
                </select>
              </label>
            </div>
            <label class="edit-field">
              <span>Notes</span>
              <input v-model="editForm.notes" type="text" maxlength="500" placeholder="Optional governance notes" />
            </label>
            <div v-if="editError" class="error-message" role="alert">{{ editError }}</div>
            <div class="edit-actions">
              <BaseButton type="button" variant="secondary" size="small" @click="editingId = null">Cancel</BaseButton>
              <BaseButton type="submit" variant="primary" size="small" :disabled="savingId === grant.grant_id">
                {{ savingId === grant.grant_id ? 'Saving...' : 'Save' }}
              </BaseButton>
            </div>
          </form>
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
import { ref, reactive, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { listGrants, revokeGrant, updateGrant, type GrantItem } from '@/api/oauth'
import { api, extractApiErrorMessage } from '@/api/client'
import type { Team } from '@/types'
import { formatRelativeTime } from '@/utils/origin'
import { useToast } from '@/composables/useToast'
import BaseButton from '@/components/BaseButton.vue'
import EmptyState from '@/components/EmptyState.vue'
import TimeDisplay from '@/components/TimeDisplay.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'

const router = useRouter()
const toast = useToast()

const grants = ref<GrantItem[]>([])
const availableTeams = ref<Team[]>([])
const loading = ref(true)
const loadError = ref<string | null>(null)
const revokeError = ref<string | null>(null)

const showRevokeConfirm = ref(false)
const revokeTarget = ref<GrantItem | null>(null)
const revokingId = ref<number | string | null>(null)

const editingId = ref<number | string | null>(null)
const savingId = ref<number | string | null>(null)
const editError = ref<string | null>(null)
const editForm = reactive({
  display_label: '',
  agent_key: '',
  client_type: '',
  notes: '',
  default_team_id: '',
  default_visibility: '' as '' | 'private' | 'team' | 'public',
  delete_policy: 'any' as 'any' | 'own_only' | 'disabled',
})

const revokeMessage = computed(() =>
  revokeTarget.value
    ? `Revoking access for "${revokeTarget.value.display_label || revokeTarget.value.client_name || revokeTarget.value.client_id}" will invalidate its tokens. You can authorize it again later.`
    : ''
)

onMounted(() => {
  loadGrants()
  void loadTeams()
})

async function loadTeams() {
  try {
    const teamList = await api.listTeams()
    availableTeams.value = [...(teamList?.owned ?? []), ...(teamList?.joined ?? [])]
  } catch {
    availableTeams.value = []
  }
}

function formatTeamLabel(teamId: number | string): string {
  const matched = availableTeams.value.find((tm) => tm.slug === String(teamId))
  return matched ? matched.name : String(teamId)
}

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

function toggleEdit(grant: GrantItem) {
  if (editingId.value === grant.grant_id) {
    editingId.value = null
    editError.value = null
    return
  }
  editingId.value = grant.grant_id
  editError.value = null
  editForm.display_label = grant.display_label ?? ''
  editForm.agent_key = grant.agent_key ?? ''
  editForm.client_type = grant.client_type ?? ''
  editForm.notes = grant.notes ?? ''
  editForm.default_visibility =
    grant.default_visibility ?? (grant.default_team_id != null ? 'team' : '')
  editForm.default_team_id =
    editForm.default_visibility === 'team'
      ? (grant.default_team_slug ?? (grant.default_team_id != null ? String(grant.default_team_id) : ''))
      : ''
  editForm.delete_policy = grant.delete_policy ?? 'any'
}

async function saveEdit(grant: GrantItem) {
  if (editForm.default_visibility === 'team' && !editForm.default_team_id.trim()) {
    editError.value = 'Please select a default team or choose a different visibility.'
    return
  }
  savingId.value = grant.grant_id
  editError.value = null
  try {
    const teamVal =
      editForm.default_visibility === 'team' && editForm.default_team_id.trim()
        ? editForm.default_team_id.trim()
        : null
    const updated = await updateGrant(grant.grant_id, {
      display_label: editForm.display_label.trim() || null,
      agent_key: editForm.agent_key.trim() || null,
      client_type: editForm.client_type.trim() || null,
      notes: editForm.notes.trim() || null,
      default_team_id: teamVal,
      default_visibility: editForm.default_visibility || null,
      delete_policy: editForm.delete_policy,
    })
    grants.value = grants.value.map(g => (g.grant_id === grant.grant_id ? { ...g, ...updated } : g))
    editingId.value = null
    toast.show('Saved connection settings', 'success')
  } catch (err: unknown) {
    editError.value = extractApiErrorMessage(err)
  } finally {
    savingId.value = null
  }
}

function viewEntries(grant: GrantItem) {
  const query: Record<string, string> = grant.agent_key
    ? { created_by_agent: grant.agent_key }
    : { auth_type: 'oauth', created_by_credential_id: String(grant.grant_id) }
  void router.push({ path: '/explore', query })
}

function askRevoke(grant: GrantItem) {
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
  color: var(--c-error);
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
  flex-direction: column;
  padding: var(--space-3) var(--space-4);
  background: var(--c-surface);
  border: 1px solid var(--c-border-strong);
  border-radius: 14px;
  gap: var(--space-3);
}

.grant-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: var(--space-3);
}

.grant-info { display: flex; flex-direction: column; gap: 4px; min-width: 0; flex: 1; }

.grant-name {
  font-size: 18px;
  font-weight: 600;
  color: var(--c-text);
}

.grant-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.meta-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  font-size: 11px;
  border-radius: 999px;
  background: var(--c-surface-lower);
  border: 1px solid var(--c-border);
  color: var(--c-text-secondary);
}

.meta-pill--mono { font-family: var(--font-mono); }

.grant-scope {
  font-size: var(--font-sm);
  color: var(--c-text-secondary);
}

.grant-meta-line {
  font-size: var(--font-xs);
  color: var(--c-text-secondary);
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.grant-created {
  font-family: var(--font-mono);
  font-size: var(--font-xs);
  color: var(--c-text-tertiary);
}

.grant-actions { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }

.grant-edit-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding-top: var(--space-3);
  border-top: 1px solid var(--c-border);
}

.edit-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: var(--space-2);
}

.edit-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--c-text-secondary);
}

.edit-field input,
.edit-field select {
  padding: 6px 10px;
  border-radius: var(--radius-md);
  border: 1px solid var(--c-border);
  background: var(--c-surface-lower);
  color: var(--c-text);
  font-size: 13px;
}

.edit-actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2);
}

.authorized-apps-tab .revoke-btn { color: var(--c-error); }

@media (max-width: 640px) {
  .revoke-btn { min-height: 44px; }
  .grant-card { align-items: stretch; }
  .grant-actions { width: 100%; justify-content: flex-end; }
}
</style>
