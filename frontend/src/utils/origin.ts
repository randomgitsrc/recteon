import type { EntryOrigin, OriginActor, OriginSummary } from '@/types'

export function formatOriginLabel(
  origin: OriginActor | OriginSummary | EntryOrigin | null | undefined,
): string {
  if (!origin) return 'Legacy / Unknown'
  const actor: OriginActor | OriginSummary | null | undefined =
    'created_by' in origin ? origin.created_by : (origin as OriginActor | OriginSummary)
  if (!actor) return 'Legacy / Unknown'
  const label = actor.display_label?.trim()
  const agentKey = actor.agent_key?.trim()
  const clientType = actor.client_type?.trim()
  const authType = actor.auth_type?.trim()

  if (label && agentKey && label !== agentKey) {
    return `${label} (${agentKey})`
  }
  if (label) return label
  if (agentKey) return agentKey
  if (clientType) return clientType
  if (authType) return authType
  return 'Legacy / Unknown'
}

export function formatEditedByLabel(
  origin: OriginActor | OriginSummary | EntryOrigin | null | undefined,
): string | null {
  if (!origin) return null
  if ('updated_by' in origin) {
    const updated = origin.updated_by
    if (!updated) return null
    const created = origin.created_by
    if (
      created &&
      created.credential_id != null &&
      updated.credential_id != null &&
      created.credential_id === updated.credential_id &&
      created.auth_type === updated.auth_type
    ) {
      return null
    }
    const createdLabel = formatOriginLabel(created)
    const updatedLabel = formatOriginLabel(updated)
    if (!updatedLabel || updatedLabel === 'Legacy / Unknown' || updatedLabel === createdLabel) {
      return null
    }
    return updatedLabel
  }
  const summary = origin as OriginSummary
  const updatedLabel = summary.updated_by_display_label?.trim() || summary.updated_by_agent_key?.trim()
  if (!updatedLabel) return null
  const creatorLabel = summary.display_label?.trim() || summary.agent_key?.trim()
  const sameAgentKey =
    summary.updated_by_agent_key &&
    summary.agent_key &&
    summary.updated_by_agent_key.trim() === summary.agent_key.trim()
  if (sameAgentKey || (creatorLabel && updatedLabel === creatorLabel)) {
    return null
  }
  return updatedLabel
}

export function suggestAgentKey(clientName: string | undefined | null): string {
  if (!clientName) return ''
  const slug = clientName
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48)
  return slug.length >= 2 ? slug : ''
}

export function formatRelativeTime(dateStr: string | null | undefined): string {
  if (!dateStr) return 'Never used'
  const date = new Date(dateStr)
  const diffSec = Math.floor((Date.now() - date.getTime()) / 1000)
  if (!Number.isFinite(diffSec)) return '—'
  if (diffSec < 60) return 'just now'
  const diffMin = Math.floor(diffSec / 60)
  if (diffMin < 60) return `${diffMin}m ago`
  const diffHour = Math.floor(diffMin / 60)
  if (diffHour < 24) return `${diffHour}h ago`
  const diffDay = Math.floor(diffHour / 24)
  return `${diffDay}d ago`
}
