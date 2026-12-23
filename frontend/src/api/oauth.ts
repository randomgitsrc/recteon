import axios, { type AxiosInstance } from 'axios'

const API_BASE = '/api/v1'

import type { CredentialActivityStats, CredentialGovernancePatch } from '@/types'

export interface GrantItem {
  grant_id: number | string
  client_id: string
  client_name: string
  scopes: string[]
  created_at: string
  display_label?: string | null
  agent_key?: string | null
  client_type?: string | null
  notes?: string | null
  default_team_id?: number | string | null
  default_team_slug?: string | null
  default_visibility?: 'private' | 'team' | 'public' | null
  delete_policy?: 'any' | 'own_only' | 'disabled' | null
  last_used_at?: string | null
  last_tool_name?: string | null
  stats?: CredentialActivityStats
}

export interface GrantListApiResponse {
  items?: GrantItem[]
  grants?: GrantItem[]
}

export interface ConsentContextParams {
  client_id: string
  redirect_uri: string
  scope?: string
  state?: string
  code_challenge?: string
  code_challenge_method?: string
  response_type?: string
  resource?: string
}

export interface ExistingGovernance {
  display_label?: string | null
  agent_key?: string | null
  default_visibility?: 'private' | 'team' | 'public' | null
  default_team_id?: number | null
  default_team_slug?: string | null
  delete_policy?: 'any' | 'own_only' | 'disabled' | null
}

export interface ConsentContextResponse {
  client_id: string
  client_name: string
  scopes: string[]
  csrf_token: string
  scope?: string
  state?: string
  request_id?: number | string
  expires_at?: string
  already_granted?: boolean
  existing_governance?: ExistingGovernance | null
  resource?: string | null
}

export interface ConsentSubmission {
  decision: 'approve' | 'deny'
  client_id: string
  state?: string
  csrf_token?: string
  display_label?: string | null
  agent_key?: string | null
  client_type?: string | null
  notes?: string | null
  default_team_id?: number | string | null
  default_visibility?: 'private' | 'team' | 'public' | null
  delete_policy?: 'any' | 'own_only' | 'disabled' | null
}

export interface ConsentResultResponse {
  decision?: 'approve' | 'deny'
  grant_id?: number | string
  redirect_to: string
}

const client: AxiosInstance = axios.create({
  baseURL: API_BASE,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
})

export async function listGrants(): Promise<GrantItem[]> {
  const response = await client.get<GrantListApiResponse>('/auth/oauth/grants')
  const data = response.data ?? {}
  return data.items ?? data.grants ?? []
}

export async function updateGrant(
  grantId: number | string,
  payload: CredentialGovernancePatch,
): Promise<GrantItem> {
  const response = await client.patch<GrantItem>(`/auth/oauth/grants/${grantId}`, payload)
  return response.data
}

export async function revokeGrant(grantId: number | string): Promise<void> {
  await client.delete(`/auth/oauth/grants/${grantId}`)
}
export async function getConsentContext(params: ConsentContextParams): Promise<ConsentContextResponse> {
  const response = await client.get<ConsentContextResponse>('/oauth/consent-context', { params })
  return response.data
}

export async function submitConsent(
  payload: ConsentSubmission,
  csrfToken: string,
): Promise<ConsentResultResponse> {
  const response = await client.post<ConsentResultResponse>('/oauth/authorize/consent', payload, {
    headers: { 'X-CSRF-Token': csrfToken },
  })
  return response.data
}
