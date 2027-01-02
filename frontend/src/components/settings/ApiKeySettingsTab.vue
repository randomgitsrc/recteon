<template>
  <div data-testid="apikeys-content" class="apikey-settings-tab">
    <div class="page-title-bar">
      <h1 class="page-title">API Keys</h1>
      <BaseButton variant="primary" @click="showCreate = true">Create Key</BaseButton>
    </div>
    <div v-if="loading" class="loading-state">
      <span>Loading...</span>
    </div>
    <div v-else-if="error" class="error-state">
      <span>{{ error }}</span>
    </div>
    <EmptyState
      v-else-if="keys.length === 0"
      icon="Database"
      heading="No API keys yet"
      description="Create one to automate entry creation."
      cta-label="Create Key"
      @cta="showCreate = true"
    />
    <div v-else class="key-list">
      <div v-for="key in keys" :key="key.id" class="key-card" :data-testid="`api-key-${key.id}`">
        <div class="key-top">
          <div class="key-info">
            <div class="key-name">{{ key.displayLabel || key.name }}</div>
            <div class="key-badges">
              <span class="meta-pill meta-pill--mono">{{ key.keyPrefix }}...</span>
              <span v-if="key.agentKey" class="meta-pill meta-pill--mono">{{ key.agentKey }}</span>
              <span v-if="key.clientType" class="meta-pill">{{ key.clientType }}</span>
              <span v-if="key.scopes && key.scopes.length" class="meta-pill meta-pill--scope" :data-testid="`api-key-scopes-${key.id}`">{{ formatKeyScopes(key.scopes) }}</span>
              <span class="meta-pill">delete: {{ key.deletePolicy || 'any' }}</span>
              <span v-if="key.defaultVisibility" class="meta-pill">vis: {{ key.defaultVisibility }}</span>
              <span v-if="key.defaultTeamId != null" class="meta-pill">team #{{ key.defaultTeamId }}</span>
            </div>
            <div class="key-meta">
              <span v-if="key.expiresAt" class="key-expiry" :class="{ 'expired': isExpired(key.expiresAt) }">
                <template v-if="isExpired(key.expiresAt)">
                  <BaseBadge status="private" />
                </template>
                <template v-else>Expires {{ formatDate(key.expiresAt) }}</template>
              </span>
              <span v-else class="key-expiry">No expiry</span>
              <span class="key-last-used">
                {{ key.lastUsedAt ? `Last used ${formatRelativeTime(key.lastUsedAt)}` : 'Never used' }}
              </span>
              <span v-if="key.lastToolName">· Tool: <code>{{ key.lastToolName }}</code></span>
              <span v-if="key.stats">
                · 7d: {{ key.stats.created_7d }} created · 30d: {{ key.stats.created_30d }}c / {{ key.stats.updated_30d }}u / {{ key.stats.deleted_30d }}d
              </span>
            </div>
            <div class="key-created">Created {{ formatDate(key.createdAt) }}</div>
          </div>
          <div class="key-actions">
            <BaseButton size="small" variant="secondary" @click="viewEntries(key)">Entries</BaseButton>
            <BaseButton size="small" variant="secondary" @click="toggleEdit(key)">
              {{ editingId === key.id ? 'Cancel' : 'Edit' }}
            </BaseButton>
            <BaseButton size="small" variant="danger" @click="confirmRevoke(key)">Revoke</BaseButton>
          </div>
        </div>

        <form
          v-if="editingId === key.id"
          class="key-edit-form"
          :data-testid="`edit-key-form-${key.id}`"
          @submit.prevent="saveEdit(key)"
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
              <input v-model="editForm.client_type" type="text" maxlength="64" placeholder="e.g. opencode, ci" />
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
          <div v-if="editError" class="form-error" role="alert">{{ editError }}</div>
          <div class="edit-actions">
            <BaseButton type="button" variant="secondary" size="small" @click="editingId = null">Cancel</BaseButton>
            <BaseButton type="submit" variant="primary" size="small" :disabled="savingId === key.id">
              {{ savingId === key.id ? 'Saving...' : 'Save' }}
            </BaseButton>
          </div>
        </form>
      </div>
    </div>

    <BaseButton
      v-if="keys.some(k => k.expiresAt && isExpired(k.expiresAt))"
      variant="secondary"
      class="cleanup-btn"
      @click="handleCleanup"
    >
      Cleanup Expired Keys
    </BaseButton>

    <Teleport to="body">
      <Transition name="dialog">
        <div v-if="showCreate" class="dialog-overlay" @click.self="showCreate = false">
          <div class="dialog" role="dialog" aria-modal="true">
            <h2 v-if="!createdKey">Create API Key</h2>
            <h2 v-else>API Key Created</h2>

            <div v-if="!createdKey">
              <div class="form-field">
                <label for="key-name">Name</label>
                <input
                  id="key-name"
                  ref="nameInput"
                  v-model="newKeyName"
                  type="text"
                  placeholder="e.g., CI Bot"
                  :disabled="creating"
                  maxlength="64"
                  @keydown.enter="handleCreate"
                />
              </div>
              <div class="form-field">
                <label for="key-expiry">Expiration</label>
                <select id="key-expiry" v-model="newKeyExpiry" :disabled="creating">
                  <option value="">Never</option>
                  <option value="7d">7 days</option>
                  <option value="30d">30 days</option>
                  <option value="90d">90 days</option>
                </select>
              </div>
              <div class="form-field">
                <label for="key-permission-preset">Access Level</label>
                <select id="key-permission-preset" v-model="newKeyScopePreset" :disabled="creating" data-testid="apikey-scope-preset">
                  <option value="full">Full access (Read, Comment &amp; Write)</option>
                  <option value="read_comment">Read + Comment (Recommended for review agents)</option>
                  <option value="read_only">Read only</option>
                </select>
              </div>
              <details class="create-governance">
                <summary>Origin &amp; Policy Defaults (Optional)</summary>
                <div class="create-governance-grid">
                  <div class="form-field">
                    <label for="key-display-label">Display Label</label>
                    <input id="key-display-label" v-model="newKeyGov.display_label" type="text" maxlength="120" :disabled="creating" />
                  </div>
                  <div class="form-field">
                    <label for="key-agent-key">Agent Key</label>
                    <input id="key-agent-key" v-model="newKeyGov.agent_key" type="text" maxlength="64" placeholder="lowercase-slug" :disabled="creating" />
                  </div>
                  <div class="form-field">
                    <label for="key-client-type">Client Type</label>
                    <input id="key-client-type" v-model="newKeyGov.client_type" type="text" maxlength="64" placeholder="opencode, ci" :disabled="creating" />
                  </div>
                  <div class="form-field">
                    <label for="key-default-visibility">Default Visibility</label>
                    <select id="key-default-visibility" v-model="newKeyGov.default_visibility" :disabled="creating">
                      <option value="">Account default (Current default)</option>
                      <option value="private">Private (Recommended)</option>
                      <option value="team" :disabled="availableTeams.length === 0">
                        {{ availableTeams.length === 0 ? 'Team (No teams yet)' : 'Team' }}
                      </option>
                      <option value="public">Public</option>
                    </select>
                  </div>
                  <div v-if="newKeyGov.default_visibility === 'team'" class="form-field">
                    <label for="key-default-team">Default Team</label>
                    <select id="key-default-team" v-model="newKeyGov.default_team_id" :disabled="creating">
                      <option value="">Select a team…</option>
                      <option v-for="team in availableTeams" :key="team.slug" :value="team.slug">
                        {{ team.name }}
                      </option>
                    </select>
                  </div>
                  <div class="form-field">
                    <label for="key-delete-policy">Delete Policy</label>
                    <select id="key-delete-policy" v-model="newKeyGov.delete_policy" :disabled="creating">
                      <option value="any">Any (Current default)</option>
                      <option value="own_only">Own entries only (Recommended)</option>
                      <option value="disabled">Disabled</option>
                    </select>
                  </div>
                </div>
              </details>
              <div v-if="createError" class="form-error">{{ createError }}</div>
              <div class="dialog-actions">
                <BaseButton variant="secondary" :disabled="creating" @click="showCreate = false">Cancel</BaseButton>
                <BaseButton variant="primary" :disabled="creating || !newKeyName.trim()" @click="handleCreate">
                  {{ creating ? 'Creating...' : 'Create' }}
                </BaseButton>
              </div>
            </div>

            <div v-else class="created-key-section">
              <p class="warning-text">
                Copy this key now — it won't be shown again!
              </p>
              <div class="key-display">
                <code class="key-value">{{ createdKey.key }}</code>
                <BaseButton size="small" variant="secondary" @click="copyKey" :title="copied ? 'Copied!' : 'Copy'">
                  {{ copied ? 'Copied!' : 'Copy' }}
                </BaseButton>
              </div>
              <div class="dialog-actions">
                <BaseButton variant="primary" @click="dismissCreated">I've Saved It</BaseButton>
              </div>
            </div>

            <button type="button" class="dialog-close" @click="handleCloseCreate" aria-label="Close">&times;</button>
          </div>
        </div>
      </Transition>
    </Teleport>

    <ConfirmDialog
      v-model:visible="showRevokeConfirm"
      title="Revoke API Key"
      :message="revokeMessage"
      confirm-label="Revoke"
      variant="destructive"
      @confirm="handleRevoke"
      @cancel="revokeTarget = null"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, nextTick, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, extractApiErrorMessage } from '@/api/client'
import { formatRelativeTime } from '@/utils/origin'
import { useToast } from '@/composables/useToast'
import { useAuthStore } from '@/stores/auth'
import BaseButton from '@/components/BaseButton.vue'
import BaseBadge from '@/components/BaseBadge.vue'
import EmptyState from '@/components/EmptyState.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import type { ApiKey, ApiKeyCreateResult, Team } from '@/types'

const router = useRouter()
const authStore = useAuthStore()
const toast = useToast()

const keys = ref<ApiKey[]>([])
const availableTeams = ref<Team[]>([])
const loading = ref(true)
const error = ref<string | null>(null)

const showCreate = ref(false)
const newKeyName = ref('')
const newKeyExpiry = ref('')
const newKeyScopePreset = ref<'full' | 'read_comment' | 'read_only'>('full')
const newKeyGov = reactive({
  display_label: '',
  agent_key: '',
  client_type: '',
  default_team_id: '',
  default_visibility: '' as '' | 'private' | 'team' | 'public',
  delete_policy: 'any' as 'any' | 'own_only' | 'disabled',
})
const creating = ref(false)
const createError = ref<string | null>(null)
const createdKey = ref<ApiKeyCreateResult | null>(null)
const nameInput = ref<HTMLInputElement | null>(null)
const copied = ref(false)

const editingId = ref<number | null>(null)
const savingId = ref<number | null>(null)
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

const showRevokeConfirm = ref(false)
const revokeTarget = ref<ApiKey | null>(null)
const revokeMessage = computed(() =>
  revokeTarget.value
    ? `Are you sure you want to revoke "${revokeTarget.value.displayLabel || revokeTarget.value.name}"? Any scripts using this key will stop working.`
    : ''
)

watch(showCreate, async (v) => {
  if (v && !createdKey.value) {
    newKeyName.value = ''
    newKeyExpiry.value = ''
    newKeyScopePreset.value = 'full'
    newKeyGov.display_label = ''
    newKeyGov.agent_key = ''
    newKeyGov.client_type = ''
    newKeyGov.default_team_id = ''
    newKeyGov.default_visibility = ''
    newKeyGov.delete_policy = 'any'
    createError.value = null
    await nextTick()
    nameInput.value?.focus()
  }
})

onMounted(() => {
  if (authStore.authState === 'authenticated') {
    loadKeys()
    void loadTeams()
  }
})

async function loadTeams() {
  try {
    const teamList = await api.listTeams()
    availableTeams.value = [...(teamList?.owned ?? []), ...(teamList?.joined ?? [])]
  } catch {
    availableTeams.value = []
  }
}

watch(() => authStore.authState, (state) => {
  if (state === 'authenticated' && keys.value.length === 0 && !loading.value && !error.value) {
    loadKeys()
  }
})

async function loadKeys() {
  loading.value = true
  error.value = null
  try {
    keys.value = await api.listApiKeys()
  } catch (err: any) {
    error.value = err?.response?.data?.error?.message || 'Failed to load API keys'
  } finally {
    loading.value = false
  }
}

async function handleCreate() {
  if (!newKeyName.value.trim()) return
  if (newKeyGov.default_visibility === 'team' && !newKeyGov.default_team_id.trim()) {
    createError.value = 'Please select a default team or choose a different visibility.'
    return
  }
  creating.value = true
  createError.value = null
  try {
    const scopes =
      newKeyScopePreset.value === 'read_comment'
        ? ['read', 'comment']
        : newKeyScopePreset.value === 'read_only'
          ? ['read']
          : undefined
    const result = await api.createApiKey(
      newKeyName.value.trim(),
      newKeyExpiry.value || undefined,
      {
        display_label: newKeyGov.display_label.trim() || undefined,
        agent_key: newKeyGov.agent_key.trim() || undefined,
        client_type: newKeyGov.client_type.trim() || undefined,
        default_team_id: newKeyGov.default_visibility === 'team' && newKeyGov.default_team_id.trim() ? newKeyGov.default_team_id.trim() : undefined,
        default_visibility: newKeyGov.default_visibility || undefined,
        delete_policy: newKeyGov.delete_policy,
        ...(scopes ? { scopes } : {}),
      },
    )
    createdKey.value = result
    await loadKeys()
  } catch (err: unknown) {
    createError.value = extractApiErrorMessage(err)
  } finally {
    creating.value = false
  }
}

function toggleEdit(key: ApiKey) {
  if (editingId.value === key.id) {
    editingId.value = null
    editError.value = null
    return
  }
  editingId.value = key.id
  editError.value = null
  editForm.display_label = key.displayLabel ?? ''
  editForm.agent_key = key.agentKey ?? ''
  editForm.client_type = key.clientType ?? ''
  editForm.notes = key.notes ?? ''
  editForm.default_visibility = key.defaultVisibility ?? (key.defaultTeamId != null ? 'team' : '')
  editForm.default_team_id = editForm.default_visibility === 'team' ? (key.defaultTeamSlug ?? (key.defaultTeamId != null ? String(key.defaultTeamId) : '')) : ''
  editForm.delete_policy = key.deletePolicy ?? 'any'
}

async function saveEdit(key: ApiKey) {
  if (editForm.default_visibility === 'team' && !editForm.default_team_id.trim()) {
    editError.value = 'Please select a default team or choose a different visibility.'
    return
  }
  savingId.value = key.id
  editError.value = null
  try {
    const teamVal = editForm.default_visibility === 'team' && editForm.default_team_id.trim() ? editForm.default_team_id.trim() : null
    const updated = await api.updateApiKey(key.id, {
      display_label: editForm.display_label.trim() || null,
      agent_key: editForm.agent_key.trim() || null,
      client_type: editForm.client_type.trim() || null,
      notes: editForm.notes.trim() || null,
      default_team_id: teamVal,
      default_visibility: editForm.default_visibility || null,
      delete_policy: editForm.delete_policy,
    })
    keys.value = keys.value.map(k => (k.id === key.id ? updated : k))
    editingId.value = null
    toast.show('Saved API key settings', 'success')
  } catch (err: unknown) {
    editError.value = extractApiErrorMessage(err)
  } finally {
    savingId.value = null
  }
}

function viewEntries(key: ApiKey) {
  const query: Record<string, string> = key.agentKey
    ? { created_by_agent: key.agentKey }
    : { auth_type: 'api_key', created_by_credential_id: String(key.id) }
  void router.push({ path: '/explore', query })
}

async function copyKey() {
  if (!createdKey.value) return
  try {
    await navigator.clipboard.writeText(createdKey.value.key)
    copied.value = true
    setTimeout(() => { copied.value = false }, 2000)
  } catch {
  }
}

function dismissCreated() {
  createdKey.value = null
  showCreate.value = false
  copied.value = false
}

function handleCloseCreate() {
  if (createdKey.value) {
    if (confirm("Have you saved your API key? It won't be shown again.")) {
      dismissCreated()
    }
  } else {
    showCreate.value = false
  }
}

function confirmRevoke(key: ApiKey) {
  revokeTarget.value = key
  showRevokeConfirm.value = true
}

async function handleRevoke() {
  if (!revokeTarget.value) return
  try {
    await api.revokeApiKey(revokeTarget.value.id)
    toast.show(`Revoked "${revokeTarget.value.name}"`, 'success')
    await loadKeys()
  } catch (err: any) {
    toast.show(err?.response?.data?.error?.message || 'Failed to revoke key', 'error')
  }
  revokeTarget.value = null
}

async function handleCleanup() {
  try {
    const count = await api.cleanupExpiredKeys()
    toast.show(`Cleaned up ${count} expired key(s)`, 'success')
    await loadKeys()
  } catch (err: any) {
    toast.show(err?.response?.data?.error?.message || 'Failed to cleanup', 'error')
  }
}

function isExpired(dateStr: string | null): boolean {
  if (!dateStr) return false
  return new Date(dateStr) < new Date()
}

function formatKeyScopes(scopes: string[]): string {
  if (scopes.includes('write')) return 'full access'
  if (scopes.includes('comment')) return 'read + comment'
  return scopes.join(' + ')
}

function formatDate(dateStr: string): string {
  return new Date(dateStr).toLocaleDateString()
}
</script>

<style scoped>
.apikey-settings-tab { }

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
  text-align: center;
  padding: var(--space-7);
  color: var(--c-error);
}

.form-error {
  color: var(--c-error);
  font-size: var(--font-sm);
  margin-top: 8px;
}

.key-list { display: flex; flex-direction: column; gap: var(--space-3); }

.key-card {
  display: flex;
  flex-direction: column;
  padding: var(--space-3) var(--space-4);
  background: var(--c-surface);
  border: 1px solid var(--c-border-strong);
  border-radius: 14px;
  gap: var(--space-3);
}

.key-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: var(--space-3);
}

.key-info { display: flex; flex-direction: column; gap: 4px; flex: 1; min-width: 0; }
.key-name { font-weight: 600; font-size: var(--font-md); color: var(--c-text); }

.key-badges {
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

.key-meta {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  font-size: var(--font-xs);
  color: var(--c-text-secondary);
}

.key-expiry.expired { color: var(--c-error); font-weight: 500; }
.key-created { font-size: var(--font-xs); color: var(--c-text-tertiary); }
.key-actions { display: flex; gap: var(--space-2); flex-wrap: wrap; }

.key-edit-form {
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

.edit-actions { display: flex; justify-content: flex-end; gap: var(--space-2); }

.cleanup-btn { margin-top: var(--space-4); }

.create-governance {
  margin-top: 8px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  padding: 8px 12px;
}

.create-governance summary {
  cursor: pointer;
  font-size: 13px;
  color: var(--c-text-secondary);
  font-weight: 500;
}

.create-governance-grid {
  margin-top: 12px;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.dialog-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0,0,0,.5);
  z-index: 9997;
  display: flex;
  align-items: center;
  justify-content: center;
}

.dialog {
  background: var(--c-surface);
  border: 1px solid var(--c-border-strong);
  border-radius: 14px;
  padding: 24px;
  max-width: 520px;
  width: 90%;
  position: relative;
}

.dialog h2 { margin: 0 0 20px; font-size: 20px; color: var(--c-text); }

.form-field { margin-bottom: 12px; }
.form-field label { display: block; font-size: 13px; color: var(--c-text-secondary); margin-bottom: 4px; }

.form-field input,
.form-field select {
  width: 100%;
  padding: 8px 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--c-border);
  background: var(--c-surface-lower);
  color: var(--c-text);
  font-size: 14px;
}

.form-field input:focus,
.form-field select:focus {
  outline: 2px solid var(--c-accent);
  outline-offset: -1px;
}

.dialog-actions { display: flex; gap: var(--space-2); justify-content: flex-end; margin-top: 20px; }

.dialog-close {
  position: absolute;
  top: 12px;
  right: 12px;
  background: none;
  border: none;
  font-size: 20px;
  color: var(--c-text-secondary);
  cursor: pointer;
  padding: 4px;
}

.warning-text {
  color: var(--c-warning);
  font-weight: 500;
  font-size: var(--font-sm);
  margin-bottom: var(--space-3);
}

.key-display {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2);
  background: var(--c-surface-lower);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
}

.key-value {
  flex: 1;
  font-family: var(--font-mono);
  font-size: var(--font-sm);
  word-break: break-all;
  user-select: all;
  color: var(--c-text);
}

.dialog-enter-active { transition: opacity 0.2s ease; }
.dialog-leave-active { transition: opacity 0.2s ease; }
.dialog-enter-from { opacity: 0; }
.dialog-leave-to { opacity: 0; }
</style>
