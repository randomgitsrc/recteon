<template>
  <div class="oauth-consent-page" data-testid="oauth-consent-page" :data-consent-state="state">
    <header class="oauth-consent-header">
      <router-link to="/" class="oauth-consent-brand"><BrandSymbol :size="24" /> Recteon</router-link>
    </header>

    <main class="oauth-consent-main">
      <section class="oauth-consent-card">
        <div
          v-if="state === 'loading'"
          class="oauth-consent-skeleton"
          data-testid="oauth-consent-skeleton"
          role="status"
          aria-live="polite"
        >
          <span class="skeleton-line skeleton-line--title" />
          <span class="skeleton-line" />
          <span class="skeleton-line skeleton-line--short" />
          <span class="skeleton-line skeleton-line--button" />
          <span class="visually-hidden">{{ t.loading }}</span>
        </div>

        <div v-else-if="state === 'unauthenticated'" class="oauth-consent-panel">
          <h1 class="oauth-consent-title">{{ t.loginTitle }}</h1>
          <p class="oauth-consent-text">{{ t.loginHint }}</p>
          <div class="oauth-consent-actions">
            <BaseButton data-testid="oauth-consent-login" variant="primary" @click="showLogin = true">
              {{ t.loginCta }}
            </BaseButton>
          </div>
        </div>

        <div v-else-if="state === 'invalid-client'" class="oauth-consent-panel">
          <h1 class="oauth-consent-title">{{ t.invalidClientTitle }}</h1>
          <p class="oauth-consent-error" data-testid="oauth-consent-error" role="alert">{{ errorMessage }}</p>
          <div class="oauth-consent-actions">
            <BaseButton data-testid="oauth-consent-back" variant="secondary" @click="goHome">
              {{ t.back }}
            </BaseButton>
          </div>
        </div>

        <div v-else-if="state === 'scope-forbidden'" class="oauth-consent-panel">
          <h1 class="oauth-consent-title">{{ t.scopeForbiddenTitle }}</h1>
          <p class="oauth-consent-text">{{ t.scopeForbiddenHint }}</p>
          <ul class="oauth-consent-forbidden" data-testid="oauth-consent-forbidden-scopes">
            <li v-for="scope in forbiddenScopes" :key="scope" class="oauth-consent-forbidden-item">{{ scope }}</li>
          </ul>
          <div class="oauth-consent-actions">
            <BaseButton data-testid="oauth-consent-back" variant="secondary" @click="goHome">
              {{ t.back }}
            </BaseButton>
          </div>
        </div>

        <div v-else-if="state === 'load-failed'" class="oauth-consent-panel">
          <h1 class="oauth-consent-title">{{ t.loadFailedTitle }}</h1>
          <p class="oauth-consent-error" data-testid="oauth-consent-error" role="alert">{{ errorMessage }}</p>
          <div class="oauth-consent-actions">
            <BaseButton data-testid="oauth-consent-retry" variant="primary" @click="loadContext">
              {{ t.retry }}
            </BaseButton>
            <BaseButton data-testid="oauth-consent-back" variant="secondary" @click="goHome">
              {{ t.back }}
            </BaseButton>
          </div>
        </div>

        <div v-else class="oauth-consent-panel">
          <p v-if="state === 'already-granted'" class="oauth-consent-notice" data-testid="oauth-consent-existing-notice">
            {{ t.existingNotice }}
          </p>

          <h1 class="oauth-consent-title">{{ t.consentTitle }}</h1>

          <p class="oauth-consent-client" data-testid="oauth-consent-client-name">
            {{ clientName }}
          </p>

          <p class="oauth-consent-text">{{ t.scopesHint }}</p>
          <ul class="oauth-consent-scopes" data-testid="oauth-consent-scopes">
            <li v-for="scope in scopes" :key="scope" class="oauth-consent-scope">
              <span class="oauth-consent-scope-name">{{ scope }}</span>
              <span class="oauth-consent-scope-desc">{{ describeScope(scope) }}</span>
            </li>
          </ul>

          <details class="oauth-consent-governance" data-testid="oauth-consent-governance">
            <summary class="oauth-consent-governance-summary">
              {{ t.governanceTitle }}
            </summary>
            <div class="oauth-consent-governance-fields">
              <label class="oauth-consent-field">
                <span>{{ t.displayLabel }}</span>
                <input
                  v-model="displayLabel"
                  data-testid="consent-display-label"
                  type="text"
                  maxlength="120"
                  :placeholder="clientName || 'My Connected App'"
                />
                <small class="oauth-consent-field-hint">{{ t.displayLabelHint }}</small>
              </label>
              <label class="oauth-consent-field">
                <span>{{ t.agentKey }}</span>
                <input
                  v-model="agentKey"
                  data-testid="consent-agent-key"
                  type="text"
                  maxlength="64"
                  :placeholder="suggestedAgentKey || 'e.g. gemini-main'"
                />
                <small class="oauth-consent-field-hint">{{ t.agentKeyHint }}</small>
              </label>
              <div class="oauth-consent-field-row">
                <label class="oauth-consent-field">
                  <span>{{ t.defaultVisibility }}</span>
                  <select v-model="defaultVisibility" data-testid="consent-default-visibility">
                    <option value="">{{ t.useGlobalDefault }}</option>
                    <option value="private">Private (Recommended)</option>
                    <option value="team" :disabled="availableTeams.length === 0">
                      {{ availableTeams.length === 0 ? 'Team (No teams yet)' : 'Team' }}
                    </option>
                    <option value="public">Public</option>
                  </select>
                </label>
                <label class="oauth-consent-field">
                  <span>{{ t.deletePolicy }}</span>
                  <select v-model="deletePolicy" data-testid="consent-delete-policy">
                    <option value="any">Any entry (Current default)</option>
                    <option value="own_only">Own entries only (Recommended)</option>
                    <option value="disabled">Disabled (read/write only)</option>
                  </select>
                </label>
              </div>
              <label v-if="defaultVisibility === 'team'" class="oauth-consent-field">
                <span>{{ t.defaultTeam }}</span>
                <select v-model="defaultTeamId" data-testid="consent-default-team-id">
                  <option value="">{{ t.selectTeam }}</option>
                  <option v-for="team in availableTeams" :key="team.slug" :value="team.slug">
                    {{ team.name }}
                  </option>
                </select>
                <small class="oauth-consent-field-hint">{{ t.defaultTeamHint }}</small>
              </label>
            </div>
          </details>

          <p class="oauth-consent-effective-policy" data-testid="oauth-consent-effective-policy">
            {{ effectivePolicySummary }}
          </p>

          <p v-if="submitError" class="oauth-consent-error" data-testid="oauth-consent-submit-error" role="alert">
            {{ submitError }}
          </p>

          <p v-if="state === 'approved'" class="oauth-consent-status" role="status">{{ t.approvedHint }}</p>
          <p v-else-if="state === 'denied'" class="oauth-consent-status" role="status">{{ t.deniedHint }}</p>

          <div v-else class="oauth-consent-actions">
            <BaseButton
              data-testid="oauth-consent-approve"
              variant="primary"
              :disabled="state === 'submitting'"
              @click="decide('approve')"
            >
              {{ state === 'submitting' ? t.submitting : t.approve }}
            </BaseButton>
            <BaseButton
              data-testid="oauth-consent-deny"
              variant="secondary"
              :disabled="state === 'submitting'"
              @click="decide('deny')"
            >
              {{ t.deny }}
            </BaseButton>
          </div>
        </div>
      </section>
    </main>

    <LoginDialog v-model:visible="showLogin" :allow-registration="true" />
  </div>
</template>

<script setup lang="ts">
import BrandSymbol from "@/components/BrandSymbol.vue"
import { ref, computed, watch, onMounted, isRef } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { getConsentContext, submitConsent } from '@/api/oauth'
import { suggestAgentKey } from '@/utils/origin'
import BaseButton from '@/components/BaseButton.vue'
import LoginDialog from '@/components/LoginDialog.vue'
import { api } from '@/api/client'
import type { ConsentContextResponse } from '@/api/oauth'
import type { Team } from '@/types'

type ConsentState =
  | 'loading'
  | 'unauthenticated'
  | 'invalid-client'
  | 'scope-forbidden'
  | 'already-granted'
  | 'load-failed'
  | 'ready'
  | 'submitting'
  | 'approved'
  | 'denied'

type ErrorKind = 'scope-forbidden' | 'invalid-client' | 'load-failed'

interface ErrorInfo {
  kind: ErrorKind
  message: string
  forbiddenScopes: string[]
}

const INVALID_CLIENT_CODES = new Set([
  'invalid_client',
  'invalid_request',
  'invalid_scope',
  'invalid_redirect_uri',
  'unsupported_response_type',
])

const SCOPE_DESCRIPTIONS: Record<string, string> = {
  read: 'Read your entries and shared content',
  comment: 'Post, reply to, and resolve review comments on accessible entries (no edit/write access)',
  write: 'Create and update entries on your behalf',
  share: 'Create and revoke share links for your entries',
  delete: 'Delete your entries',
}

const t = {
  loading: 'Loading authorization request…',
  loginTitle: 'Sign in to authorize this application',
  loginHint: 'You need to be signed in before granting an application access to your account.',
  loginCta: 'Sign in',
  back: 'Back to home',
  invalidClientTitle: 'This application cannot be authorized',
  scopeForbiddenTitle: 'The requested permissions cannot be granted',
  scopeForbiddenHint: 'This application asked for permissions your account cannot grant:',
  loadFailedTitle: 'Unable to load the authorization request',
  retry: 'Retry',
  consentTitle: 'Authorize application',
  scopesHint: 'This application will be able to:',
  approve: 'Approve',
  deny: 'Deny',
  submitting: 'Submitting…',
  approvedHint: 'Authorization approved. Returning to the application…',
  deniedHint: 'Authorization denied. Returning to the application…',
  existingNotice: 'You have already authorized this application. Your saved settings are loaded below — leave them as-is to keep, edit to update, or clear a field to reset it.',
  unknownScope: 'Access this account',
  governanceTitle: 'Optional: Name & set default policies',
  displayLabel: 'Connection Label',
  displayLabelHint: 'Friendly name shown in Settings and entry origin badges.',
  agentKey: 'Agent Key',
  agentKeyHint: 'Short unique ID for filtering entries by agent (reusable after revocation).',
  defaultVisibility: 'Default Visibility',
  useGlobalDefault: 'Use account default (Current default)',
  teamRequiredError: 'Please select a default team or choose a different visibility.',
  deletePolicy: 'Delete Policy',
  defaultTeam: 'Default Team',
  selectTeam: 'Select a team…',
  defaultTeamHint: 'Entries created without an explicit team or visibility go here (team-only).',
  csrfRefreshed: 'Your authorization session expired and was refreshed. Please click Approve again.',
  agentKeyConflict: 'This Agent Key is already used by another active connection. Pick another key or revoke the active one in Settings.',
}

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

const state = ref<ConsentState>('loading')
const context = ref<ConsentContextResponse | null>(null)
const errorMessage = ref('')
const forbiddenScopes = ref<string[]>([])
const submitError = ref('')
const showLogin = ref(false)

const displayLabel = ref('')
const agentKey = ref('')
const defaultVisibility = ref<'' | 'private' | 'team' | 'public'>('')
const deletePolicy = ref<'any' | 'own_only' | 'disabled'>('any')
const defaultTeamId = ref<string | number>('')
const availableTeams = ref<Team[]>([])

const authState = computed<'loading' | 'authenticated' | 'anonymous'>(() => {
  const raw = (authStore as unknown as { authState?: unknown }).authState
  return (isRef(raw) ? raw.value : raw) as 'loading' | 'authenticated' | 'anonymous'
})

const clientName = computed(() => context.value?.client_name || context.value?.client_id || '')
const suggestedAgentKey = computed(() => suggestAgentKey(clientName.value))
const scopes = computed(() => context.value?.scopes ?? [])

const effectivePolicySummary = computed(() => {
  let visLabel = 'Account default'
  if (defaultVisibility.value === 'private') {
    visLabel = 'Private'
  } else if (defaultVisibility.value === 'public') {
    visLabel = 'Public'
  } else if (defaultVisibility.value === 'team') {
    const matched = availableTeams.value.find(
      (tm) => tm.slug === String(defaultTeamId.value),
    )
    visLabel = matched ? `Team (${matched.name})` : defaultTeamId.value ? `Team (${defaultTeamId.value})` : 'Team (select a team)'
  }
  const delLabel =
    deletePolicy.value === 'own_only'
      ? 'Own entries only'
      : deletePolicy.value === 'disabled'
        ? 'Disabled'
        : 'Any entry'
  return `Effective policy: Visibility ${visLabel} · Delete ${delLabel}`
})

watch(defaultVisibility, (vis) => {
  if (vis !== 'team') {
    defaultTeamId.value = ''
  }
})

function describeScope(scope: string): string {
  return SCOPE_DESCRIPTIONS[scope] ?? t.unknownScope
}

function asErrorResponse(err: unknown): { status?: number; data?: Record<string, unknown> } | undefined {
  const response = (err as { response?: { status?: number; data?: Record<string, unknown> } } | null)?.response
  return response ?? undefined
}

function extractErrorInfo(err: unknown): ErrorInfo {
  const response = asErrorResponse(err)
  const data = response?.data ?? {}
  const error = (data.error ?? {}) as Record<string, unknown>
  const details = (error.details ?? {}) as Record<string, unknown>
  const code = typeof error.code === 'string' ? error.code : ''
  const message = typeof error.message === 'string' ? error.message : ''
  const rawForbidden = error.forbidden_scopes ?? details.forbidden_scopes ?? data.forbidden_scopes
  const forbidden = Array.isArray(rawForbidden) ? rawForbidden.map((item) => String(item)) : []

  if (code === 'scope_forbidden' || forbidden.length > 0) {
    return {
      kind: 'scope-forbidden',
      message: message || t.scopeForbiddenTitle,
      forbiddenScopes: forbidden,
    }
  }

  const status = response?.status
  if (INVALID_CLIENT_CODES.has(code) || (typeof status === 'number' && status >= 400 && status < 500 && status !== 401)) {
    return {
      kind: 'invalid-client',
      message: message || t.invalidClientTitle,
      forbiddenScopes: [],
    }
  }

  const fallback = err instanceof Error && err.message ? err.message : ''
  return {
    kind: 'load-failed',
    message: message || fallback || t.loadFailedTitle,
    forbiddenScopes: [],
  }
}

function consentParams() {
  const query = route.query as Record<string, string | string[] | undefined>
  const read = (key: string): string | undefined => {
    const value = query[key]
    if (Array.isArray(value)) return value[0]
    return value ?? undefined
  }
  return {
    client_id: read('client_id') ?? '',
    redirect_uri: read('redirect_uri') ?? '',
    scope: read('scope'),
    state: read('state'),
    code_challenge: read('code_challenge'),
    code_challenge_method: read('code_challenge_method'),
    response_type: read('response_type'),
    resource: read('resource'),
  }
}

function goHome(): void {
  void router.push('/')
}

async function loadContext(): Promise<void> {
  state.value = 'loading'
  errorMessage.value = ''
  forbiddenScopes.value = []
  submitError.value = ''
  try {
    const data = await getConsentContext(consentParams())
    context.value = data
    state.value = data.already_granted ? 'already-granted' : 'ready'
    try {
      const teamList = await api.listTeams()
      availableTeams.value = [...(teamList?.owned ?? []), ...(teamList?.joined ?? [])]
    } catch {
      availableTeams.value = []
    }
    if (data.already_granted && data.existing_governance) {
      const eg = data.existing_governance
      displayLabel.value = eg.display_label ?? ''
      agentKey.value = eg.agent_key ?? ''
      deletePolicy.value = eg.delete_policy ?? 'any'
      if (eg.default_visibility) {
        defaultVisibility.value = eg.default_visibility
      } else if (eg.default_team_id != null || eg.default_team_slug) {
        defaultVisibility.value = 'team'
      } else {
        defaultVisibility.value = ''
      }
      if (defaultVisibility.value === 'team') {
        defaultTeamId.value = eg.default_team_slug ?? (eg.default_team_id != null ? String(eg.default_team_id) : '')
      } else {
        defaultTeamId.value = ''
      }
    }
  } catch (err) {
    const info = extractErrorInfo(err)
    errorMessage.value = info.message
    if (info.kind === 'scope-forbidden') {
      forbiddenScopes.value = info.forbiddenScopes
      state.value = 'scope-forbidden'
    } else if (info.kind === 'invalid-client') {
      state.value = 'invalid-client'
    } else {
      state.value = 'load-failed'
    }
  }
}

function redirectTo(url: string | undefined): void {
  if (!url) return
  try {
    window.location.assign(url)
  } catch {
    state.value = 'load-failed'
    errorMessage.value = t.loadFailedTitle
  }
}

async function decide(decision: 'approve' | 'deny'): Promise<void> {
  if (!context.value || state.value === 'submitting') return
  const csrfToken = context.value.csrf_token
  const previous: ConsentState = state.value
  submitError.value = ''
  state.value = 'submitting'
  try {
    const payload: Parameters<typeof submitConsent>[0] = {
      decision,
      client_id: context.value.client_id,
      state: context.value.state,
      csrf_token: csrfToken,
    }
    if (decision === 'approve') {
      if (defaultVisibility.value === 'team' && !String(defaultTeamId.value || '').trim()) {
        submitError.value = t.teamRequiredError
        state.value = previous
        return
      }
      const trimmedLabel = displayLabel.value.trim()
      const trimmedAgentKey = agentKey.value.trim()
      const isReauth = Boolean(context.value.already_granted)
      if (isReauth) {
        payload.display_label = trimmedLabel || null
        payload.agent_key = trimmedAgentKey || null
        payload.default_visibility = defaultVisibility.value || null
        payload.delete_policy = deletePolicy.value || 'any'
        payload.default_team_id =
          defaultVisibility.value === 'team' && defaultTeamId.value
            ? String(defaultTeamId.value)
            : null
      } else {
        if (trimmedLabel) payload.display_label = trimmedLabel
        if (trimmedAgentKey) payload.agent_key = trimmedAgentKey
        if (defaultVisibility.value) payload.default_visibility = defaultVisibility.value
        if (deletePolicy.value && deletePolicy.value !== 'any') payload.delete_policy = deletePolicy.value
        if (defaultVisibility.value === 'team' && defaultTeamId.value) {
          payload.default_team_id = String(defaultTeamId.value)
        }
      }
    }
    const result = await submitConsent(payload, csrfToken)
    state.value = decision === 'approve' ? 'approved' : 'denied'
    redirectTo(result?.redirect_to)
  } catch (err) {
    const resp = asErrorResponse(err)
    const errObj = (resp?.data?.error ?? {}) as Record<string, unknown>
    const errCode = typeof errObj.code === 'string' ? errObj.code : ''
    if (errCode === 'CSRF_INVALID') {
      try {
        const refreshed = await getConsentContext(consentParams())
        context.value = refreshed
        submitError.value = t.csrfRefreshed
      } catch {
        submitError.value = extractErrorInfo(err).message
      }
      state.value = previous
      return
    }
    if (resp?.status === 409) {
      submitError.value = typeof errObj.message === 'string' && errObj.message
        ? errObj.message
        : t.agentKeyConflict
      state.value = previous
      return
    }
    submitError.value = extractErrorInfo(err).message
    state.value = previous
  }
}

onMounted(() => {
  if (authState.value === 'authenticated') {
    void loadContext()
  } else if (authState.value === 'anonymous') {
    state.value = 'unauthenticated'
  } else {
    state.value = 'loading'
  }
})

watch(defaultVisibility, (next) => {
  if (next !== 'team') {
    defaultTeamId.value = ''
  }
})

watch(authState, (next) => {
  if (next === 'authenticated' && (state.value === 'unauthenticated' || state.value === 'loading')) {
    showLogin.value = false
    void loadContext()
  } else if (next === 'anonymous' && (state.value === 'loading' || state.value === 'ready')) {
    state.value = 'unauthenticated'
  }
})
</script>

<style scoped>
.oauth-consent-page {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: var(--bg-primary);
  color: var(--text-primary);
}

.oauth-consent-header {
  display: flex;
  align-items: center;
  height: var(--header-height);
  padding: 0 var(--space-4);
  border-bottom: 1px solid var(--c-border);
}

.oauth-consent-brand {
  font-size: var(--font-md);
  font-weight:600;
  color: var(--text-primary);
  text-decoration: none;
}

.oauth-consent-main {
  flex: 1;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: var(--space-6) var(--space-4);
}

.oauth-consent-card {
  width: 100%;
  max-width: 480px;
  padding: var(--space-6);
  background: var(--bg-secondary);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-lg);
}

.oauth-consent-title {
  margin: 0 0 var(--space-3);
  font-size: var(--font-lg);
  font-weight: 700;
  color: var(--text-primary);
}

.oauth-consent-client {
  margin: 0 0 var(--space-4);
  font-size: var(--font-md);
  font-weight: 600;
  color: var(--c-accent-secondary);
  word-break: break-word;
}

.oauth-consent-text {
  margin: 0 0 var(--space-3);
  font-size: var(--font-sm);
  line-height: 1.6;
  color: var(--text-secondary);
}

.oauth-consent-notice {
  margin: 0 0 var(--space-4);
  padding: var(--space-2) var(--space-3);
  font-size: var(--font-sm);
  line-height: 1.5;
  color: var(--text-secondary);
  background: var(--bg-tertiary);
  border: 1px solid var(--c-border);
  border-left: 3px solid var(--c-accent);
  border-radius: var(--radius-md);
}

.oauth-consent-scopes,
.oauth-consent-forbidden {
  margin: 0 0 var(--space-4);
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.oauth-consent-scope {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}

.oauth-consent-scope-name,
.oauth-consent-forbidden-item {
  font-size: var(--font-sm);
  font-weight: 600;
  color: var(--text-primary);
}

.oauth-consent-forbidden-item::before {
  content: '· ';
  color: var(--c-error);
}

.oauth-consent-scope-desc {
  font-size: var(--font-xs);
  line-height: 1.5;
  color: var(--text-tertiary);
}

.oauth-consent-error {
  margin: 0 0 var(--space-4);
  font-size: var(--font-sm);
  line-height: 1.6;
  color: var(--c-error);
}

.oauth-consent-status {
  margin: 0;
  font-size: var(--font-sm);
  color: var(--text-secondary);
}

.oauth-consent-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: var(--space-3);
}

.oauth-consent-skeleton {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.skeleton-line {
  display: block;
  height: 12px;
  border-radius: var(--radius-sm);
  background: var(--c-border);
}

.skeleton-line--title {
  height: 20px;
  width: 60%;
}

.skeleton-line--short {
  width: 40%;
}

.skeleton-line--button {
  height: 40px;
  width: 160px;
  margin-top: var(--space-2);
}

.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

@media (max-width: 640px) {
  .oauth-consent-main {
    padding: var(--space-4);
  }

  .oauth-consent-card {
    padding: var(--space-4);
  }

  .oauth-consent-actions .base-button {
    min-height: 44px;
  }
}
.oauth-consent-governance {
  margin: 0 0 var(--space-4);
  padding: var(--space-3);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--bg-tertiary);
}

.oauth-consent-governance-summary {
  cursor: pointer;
  font-size: var(--font-sm);
  font-weight: 600;
  color: var(--text-primary);
  list-style: disclosure-closed inside;
}

.oauth-consent-governance[open] .oauth-consent-governance-summary {
  list-style: disclosure-open inside;
  margin-bottom: var(--space-3);
}

.oauth-consent-governance-fields {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.oauth-consent-field-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--space-3);
}

.oauth-consent-field {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  font-size: var(--font-xs);
  color: var(--text-secondary);
}

.oauth-consent-field input,
.oauth-consent-field select {
  padding: 6px 10px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-sm);
  background: var(--bg-primary);
  color: var(--text-primary);
  font-size: var(--font-sm);
}

@media (max-width: 480px) {
  .oauth-consent-field-row {
    grid-template-columns: 1fr;
  }
}

.oauth-consent-brand { display:inline-flex; align-items:center; gap:8px; }
.oauth-consent-field-hint {
  display: block;
  margin-top: 2px;
  font-size: 11px;
  line-height: 1.4;
  opacity: 0.7;
}
.oauth-consent-effective-policy {
  margin: 0.75rem 0 0;
  font-size: 0.8125rem;
  color: var(--color-text-secondary, #64748b);
}
</style>
