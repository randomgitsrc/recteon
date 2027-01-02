import axios, { type AxiosInstance } from 'axios'
import type { Entry, File, EntryListResponse, ListEntriesParams, OriginFilterOptions, AuthResponse, User, UserListResponse, ListUsersParams, ApiKey, ApiKeyCreateResult, CredentialGovernancePatch, ShareInfo, ShareCreateResult, StarItem, StarListParams, StarListResponse, CountdownInfo, Team, TeamDetail, TeamListResponse, TeamMemberRef, PublishResult, PublishLimits, UserQuota, RevisionListResponse, RevisionDetail, CreateRevisionRequest, CreateRevisionResponse, EntryThread, ThreadListResponse, CreateThreadRequest, CreateThreadEventRequest, ThreadMutationResponse } from '@/types'
import type { EntryResponse, FileResponse, EntryListItemResponse, EntryListApiResponse, AuthApiResponse, UserApiResponse, UserListApiResponse, ApiKeyResponse, ApiKeyCreateResponse, ApiKeyListApiResponse, ShareResponse, ShareCreateResponse, ShareListApiResponse, StarApiResponse, StarListItemResponse, StarListApiResponse, TombstoneItemResponse, CountdownResponse, RemoveStarsResponse, TeamListApiResponse, TeamDetailResponse, CreateEntryRequestPayload, CreateEntryApiResponse, PublicLimitsApiResponse, UserQuotaApiResponse } from './types'

const API_BASE = '/api/v1'

export function extractApiErrorMessage(err: unknown): string {
  const response = (err as { response?: { status?: number; data?: unknown } } | null)?.response
  const status = response?.status
  const data = response?.data as Record<string, unknown> | undefined

  if (status === 429) {
    return '请求过于频繁，请稍后重试'
  }

  const errorMessage = (data?.error as { message?: unknown } | undefined)?.message
  if (typeof errorMessage === 'string' && errorMessage.trim()) {
    return errorMessage
  }

  if (typeof data?.message === 'string' && data.message.trim()) {
    return data.message
  }

  const detail = data?.detail as unknown
  if (typeof detail === 'string' && detail.trim()) {
    return detail
  }
  if (Array.isArray(detail)) {
    const joined = detail
      .map((d) => {
        const msg = (d as { msg?: unknown } | null)?.msg
        if (typeof msg === 'string' && msg.trim()) return msg
        try {
          return JSON.stringify(d)
        } catch {
          return String(d)
        }
      })
      .filter((s): s is string => typeof s === 'string' && s.trim().length > 0)
      .join('；')
    if (joined.trim()) return joined
  }

  const fallback = (err as { message?: unknown } | null)?.message
  if (typeof fallback === 'string' && fallback.trim()) return fallback
  return '发布失败，请稍后重试'
}

export function transformFile(file: FileResponse): File {
  const isPrimary = Boolean(file.is_primary)
  return {
    id: file.id,
    path: file.path,
    filename: file.filename,
    language: file.language,
    isBinary: file.is_binary,
    size: file.size,
    lineCount: file.line_count,
    is_primary: isPrimary,
    isPrimary,
  }
}

class RecteonAPI {
  private client: AxiosInstance
  private listEntriesController: AbortController | null = null

  constructor() {
    this.client = axios.create({
      baseURL: API_BASE,
      timeout: 15000,
      withCredentials: true,
      headers: {
        'Content-Type': 'application/json',
      },
    })

    this.client?.interceptors?.response?.use(
      (response) => response,
      (error) => {
        if (error.response?.status === 401) {
          this.client.post('/auth/logout').catch(() => {})
          window.dispatchEvent(new CustomEvent('recteon:auth-expired'))
        }
        return Promise.reject(error)
      }
    )
  }

  private transformFile(file: FileResponse): File {
    return transformFile(file)
  }

  private transformCountdown(countdown?: CountdownResponse | null): CountdownInfo | null {
    if (!countdown) return null
    return {
      status: countdown.status as CountdownInfo['status'],
      remainingDays: countdown.remaining_days,
      archiveDeleteAt: countdown.archive_delete_at,
    }
  }

  private transformListItem(entry: EntryListItemResponse): Entry {
    return {
      id: entry.id,
      slug: entry.slug,
      summary: entry.summary,
      tags: entry.tags,
      status: entry.status as 'active' | 'archived',
      files: [],
      fileCount: entry.file_count,
      isPublic: entry.is_public ?? true,
      ownerId: entry.owner_id ?? null,
      username: entry.username,
      expiresAt: entry.expires_at,
      archivedAt: entry.archived_at ?? null,
      createdAt: entry.created_at,
      teamId: entry.team_id ?? null,
      team: entry.team ? { slug: entry.team.slug, name: entry.team.name } : null,
      teams: entry.teams
        ? entry.teams.map(t => ({ slug: t.slug, name: t.name }))
        : (entry.team ? [{ slug: entry.team.slug, name: entry.team.name }] : []),
      starCount: entry.star_count ?? 0,
      isStarred: entry.is_starred ?? false,
      countdown: this.transformCountdown(entry.countdown),
      origin: entry.origin,
    }
  }

  private transformEntry(entry: EntryResponse): Entry {
    return {
      id: entry.id,
      slug: entry.slug,
      summary: entry.summary,
      tags: entry.tags,
      status: entry.status as 'active' | 'archived',
      files: entry.files.map(f => this.transformFile(f)),
      isPublic: entry.is_public ?? true,
      ownerId: entry.owner_id ?? null,
      username: entry.username,
      expiresAt: entry.expires_at,
      archivedAt: entry.archived_at ?? null,
      createdAt: entry.created_at,
      updatedAt: entry.updated_at,
      teamId: entry.team_id ?? null,
      team: entry.team ? { slug: entry.team.slug, name: entry.team.name } : null,
      teams: entry.teams
        ? entry.teams.map(t => ({ slug: t.slug, name: t.name }))
        : (entry.team ? [{ slug: entry.team.slug, name: entry.team.name }] : []),
      shareContext: entry.share_context
        ? {
            isShareAccess: entry.share_context.is_share_access,
            sharedBy: entry.share_context.shared_by,
          }
        : null,
      revokedShares: entry.revoked_shares ?? undefined,
      readStats: entry.read_stats
        ? {
            totalCount: entry.read_stats.total_count,
            uniqueReaders: entry.read_stats.unique_readers,
            byChannel: entry.read_stats.by_channel,
            lastReadAt: entry.read_stats.last_read_at,
          }
        : null,
      starCount: entry.star_count ?? 0,
      isStarred: entry.is_starred ?? false,
      countdown: this.transformCountdown(entry.countdown),
      origin: entry.origin,
      auditEvents: entry.audit_events,
      entry_uid: entry.entry_uid ?? null,
      head_version: entry.head_version ?? 0,
      resolved_version: entry.resolved_version ?? null,
      is_historical: entry.is_historical ?? false,
      audience_generation: entry.audience_generation ?? 1,
      team_history_start_version: entry.team_history_start_version ?? 1,
      pinned_url: entry.pinned_url ?? null,
    }
  }

  private transformUser(user: UserApiResponse): User {
    return {
      id: user.id,
      username: user.username,
      displayName: user.display_name,
      isActive: user.is_active,
      isAdmin: user.is_admin,
      createdAt: user.created_at,
      disabledAt: user.disabled_at ?? null,
      disabledBy: user.disabled_by ?? null,
    }
  }

  // --- Entry API --- //

  async listEntries(params?: ListEntriesParams): Promise<EntryListResponse> {
    this.listEntriesController?.abort()
    const controller = new AbortController()
    this.listEntriesController = controller
    try {
      const response = await this.client.get<EntryListApiResponse>('/entries', {
        signal: controller.signal,
        params: {
          q: params?.q,
          tags: params?.tags?.join(','),
          status: params?.status,
          owner: params?.owner,
          starred: params?.starred,
          team: params?.team,
          created_by_agent: params?.createdByAgent,
          client_type: params?.clientType,
          auth_type: params?.authType,
          created_by_credential_id: params?.createdByCredentialId,
          sort: params?.sort,
          page: params?.page,
          per_page: params?.perPage,
        },
      })

      return {
        items: response.data.items.map(e => this.transformListItem(e)),
        total: response.data.total,
        page: response.data.page,
        perPage: response.data.per_page,
        ownerFound: response.data.owner_found ?? null,
      }
    } finally {
      if (this.listEntriesController === controller) {
        this.listEntriesController = null
      }
    }
  }

  async getOriginOptions(params?: {
    owner?: string
    status?: string
    starred?: boolean
    team?: string
    q?: string
    tags?: string[]
  }): Promise<OriginFilterOptions> {
    const response = await this.client.get<{
      clients: { value: string; count: number }[]
      agents: { value: string; count: number }[]
      auth_types: { value: string; count: number }[]
      unknown_client_count: number
    }>('/entries/origin-options', {
      params: {
        owner: params?.owner,
        status: params?.status,
        starred: params?.starred,
        team: params?.team,
        q: params?.q,
        tags: params?.tags?.join(','),
      },
    })
    return {
      clients: response.data.clients ?? [],
      agents: response.data.agents ?? [],
      authTypes: response.data.auth_types ?? [],
      unknownClientCount: response.data.unknown_client_count ?? 0,
    }
  }

  async getEntry(
    slug: string,
    shareTokenOrOptions?: string | { shareToken?: string; includeAudit?: boolean; version?: number },
    includeAudit?: boolean,
  ): Promise<Entry> {
    const query: Record<string, string> = {}
    if (typeof shareTokenOrOptions === 'object' && shareTokenOrOptions !== null) {
      if (shareTokenOrOptions.shareToken) query.share = shareTokenOrOptions.shareToken
      if (shareTokenOrOptions.includeAudit) query.include_audit = 'true'
      if (shareTokenOrOptions.version != null && shareTokenOrOptions.version >= 1) {
        query.v = String(shareTokenOrOptions.version)
      }
    } else {
      if (shareTokenOrOptions) query.share = shareTokenOrOptions
      if (includeAudit) query.include_audit = 'true'
    }
    const config = Object.keys(query).length > 0 ? { params: query } : undefined
    const response = await this.client.get<EntryResponse>(`/entries/${slug}`, config)
    return this.transformEntry(response.data)
  }

  async resolvePinnedRevision(
    entryUid: string,
    version: number,
    options?: { shareToken?: string },
  ): Promise<Entry> {
    const params: Record<string, string> = {}
    if (options?.shareToken) params.share = options.shareToken
    const config = Object.keys(params).length > 0 ? { params } : undefined
    const response = await this.client.get<EntryResponse>(
      `/r/${encodeURIComponent(entryUid)}/${version}`,
      config,
    )
    return this.transformEntry(response.data)
  }

  async listRevisions(
    slug: string,
    params?: { limit?: number; offset?: number },
  ): Promise<RevisionListResponse> {
    const query: Record<string, number> = {}
    if (params?.limit != null) query.limit = params.limit
    if (params?.offset != null) query.offset = params.offset
    const config = Object.keys(query).length > 0 ? { params: query } : undefined
    const response = await this.client.get<RevisionListResponse>(
      `/entries/${encodeURIComponent(slug)}/revisions`,
      config,
    )
    return response.data
  }

  async getRevision(slug: string, version: number): Promise<RevisionDetail> {
    const response = await this.client.get<RevisionDetail>(
      `/entries/${encodeURIComponent(slug)}/revisions/${version}`,
    )
    return response.data
  }

  async createRevision(
    slug: string,
    payload: CreateRevisionRequest | FormData,
    options?: { ifMatch?: string; idempotencyKey?: string; onUploadProgress?: (percent: number) => void },
  ): Promise<CreateRevisionResponse> {
    const headers: Record<string, string> = {}
    if (options?.ifMatch) headers['If-Match'] = options.ifMatch
    if (options?.idempotencyKey) headers['Idempotency-Key'] = options.idempotencyKey

    let useMultipart = payload instanceof FormData
    let body: FormData | Record<string, unknown>

    if (payload instanceof FormData) {
      body = payload
    } else {
      const hasBinaryFile = (payload.upsert_files ?? []).some(item => item.file instanceof Blob)
      if (hasBinaryFile) {
        const formData = new FormData()
        const manifestUpserts = (payload.upsert_files ?? []).map((item, idx) => {
          if (item.file instanceof Blob) {
            const partName = item.part || `file_${idx}`
            formData.append(partName, item.file, item.filename || item.path)
            return {
              path: item.path,
              filename: item.filename || item.path.split('/').pop() || item.path,
              part: partName,
              ...(item.is_primary !== undefined ? { is_primary: item.is_primary } : {}),
              ...(item.language !== undefined ? { language: item.language } : {}),
              ...(item.is_binary !== undefined ? { is_binary: item.is_binary } : {}),
            }
          }
          return {
            path: item.path,
            ...(item.filename !== undefined ? { filename: item.filename } : {}),
            ...(item.content !== undefined ? { content: item.content } : {}),
            ...(item.content_base64 !== undefined ? { content_base64: item.content_base64 } : {}),
            ...(item.is_primary !== undefined ? { is_primary: item.is_primary } : {}),
            ...(item.language !== undefined ? { language: item.language } : {}),
            ...(item.is_binary !== undefined ? { is_binary: item.is_binary } : {}),
          }
        })
        const manifest: Record<string, unknown> = {
          ...payload,
          upsert_files: manifestUpserts,
        }
        formData.append('manifest', JSON.stringify(manifest))
        useMultipart = true
        body = formData
      } else {
        body = { ...payload }
      }
    }

    const response = await this.client.post<CreateRevisionResponse>(
      `/entries/${encodeURIComponent(slug)}/revisions`,
      body,
      {
        headers,
        timeout: useMultipart ? 120_000 : 30_000,
        onUploadProgress: (progressEvent) => {
          if (!options?.onUploadProgress) return
          const total = progressEvent.total ?? 0
          if (total > 0) {
            options.onUploadProgress(Math.min(100, Math.round((progressEvent.loaded * 100) / total)))
          }
        },
      },
    )
    return response.data
  }

  // --- G16 Thread / Annotation API --- //

  async listThreads(
    slug: string,
    params?: {
      status?: 'open' | 'resolved' | 'all'
      cursor?: string | null
      version?: number | null
      include_events?: boolean
      limit?: number
    },
  ): Promise<ThreadListResponse> {
    const query: Record<string, string | number | boolean> = {}
    if (params?.status) query.status = params.status
    if (params?.cursor) query.cursor = params.cursor
    if (params?.version != null && params.version >= 1) query.version = params.version
    if (params?.include_events !== undefined) query.include_events = params.include_events
    if (params?.limit != null) query.limit = params.limit
    const config = Object.keys(query).length > 0 ? { params: query } : undefined
    const response = await this.client.get<ThreadListResponse>(
      `/entries/${encodeURIComponent(slug)}/threads`,
      config,
    )
    return response.data
  }

  async getThread(slug: string, threadId: number): Promise<EntryThread> {
    const response = await this.client.get<EntryThread>(
      `/entries/${encodeURIComponent(slug)}/threads/${threadId}`,
    )
    return response.data
  }

  async createThread(
    slug: string,
    payload: CreateThreadRequest,
    options?: { idempotencyKey?: string },
  ): Promise<ThreadMutationResponse> {
    const headers: Record<string, string> = {}
    if (options?.idempotencyKey) headers['Idempotency-Key'] = options.idempotencyKey
    const config = Object.keys(headers).length > 0 ? { headers } : undefined
    const response = await this.client.post<ThreadMutationResponse>(
      `/entries/${encodeURIComponent(slug)}/threads`,
      payload,
      config,
    )
    return response.data
  }

  async createThreadEvent(
    slug: string,
    threadId: number,
    payload: CreateThreadEventRequest,
    options?: { idempotencyKey?: string },
  ): Promise<ThreadMutationResponse> {
    const headers: Record<string, string> = {}
    if (options?.idempotencyKey) headers['Idempotency-Key'] = options.idempotencyKey
    const config = Object.keys(headers).length > 0 ? { headers } : undefined
    const response = await this.client.post<ThreadMutationResponse>(
      `/entries/${encodeURIComponent(slug)}/threads/${threadId}/events`,
      payload,
      config,
    )
    return response.data
  }

  async toggleEntryVisibility(slug: string, isPublic: boolean): Promise<Entry> {
    const response = await this.client.patch<EntryResponse>(`/entries/${slug}`, {
      is_public: isPublic,
    })
    return this.transformEntry(response.data)
  }

  async updateEntry(slug: string, data: { expires_in?: string; is_public?: boolean; summary?: string; tags?: string[]; team_id?: string | null; team_ids?: string[] }): Promise<Entry> {
    const response = await this.client.patch<EntryResponse>(`/entries/${slug}`, data)
    return this.transformEntry(response.data)
  }

  // contract: G12-C2
  async appendEntryFiles(
    slug: string,
    files: globalThis.File[],
    options?: {
      pathPrefix?: string
      paths?: string[]
      idempotencyKey?: string
      onUploadProgress?: (percent: number) => void
    },
  ): Promise<Entry> {
    const formData = new FormData()
    for (const file of files) {
      formData.append('files', file)
    }
    const trimmedPrefix = options?.pathPrefix?.trim()
    if (trimmedPrefix) {
      formData.append('path_prefix', trimmedPrefix)
    }
    if (options?.paths?.length) {
      for (const p of options.paths) {
        formData.append('paths', p)
      }
    }
    const headers: Record<string, string> = {
      'Content-Type': 'multipart/form-data',
    }
    if (options?.idempotencyKey) {
      headers['Idempotency-Key'] = options.idempotencyKey
    }
    const response = await this.client.post<EntryResponse>(
      `/entries/${encodeURIComponent(slug)}/files`,
      formData,
      {
        headers,
        timeout: 120_000,
        onUploadProgress: (progressEvent) => {
          if (!options?.onUploadProgress) return
          const total = progressEvent.total ?? 0
          if (total > 0) {
            options.onUploadProgress(Math.min(100, Math.round((progressEvent.loaded * 100) / total)))
          }
        },
      },
    )
    return this.transformEntry(response.data)
  }

  async removeEntryFromTeam(
    slug: string,
    teamSlug: string,
  ): Promise<{ ok: boolean; slug: string; removedTeam: string; remainingTeamCount: number }> {
    const response = await this.client.delete<{
      ok: boolean
      slug: string
      removed_team: string
      remaining_team_count: number
    }>(`/entries/${encodeURIComponent(slug)}/teams/${encodeURIComponent(teamSlug)}`)
    const data = response.data
    return {
      ok: data.ok,
      slug: data.slug,
      removedTeam: data.removed_team,
      remainingTeamCount: data.remaining_team_count,
    }
  }

  async deleteEntry(slug: string): Promise<void> {
    await this.client.delete(`/entries/${slug}`)
  }

  async createEntry(payload: CreateEntryRequestPayload): Promise<PublishResult> {
    const response = await this.client.post<CreateEntryApiResponse>('/entries', payload)
    const data = response.data
    return {
      slug: data.slug,
      expiresAt: data.expires_at,
      pageLink: `${window.location.origin}/${data.slug}`,
      rawLink: `${window.location.origin}/${data.slug}/raw`,
      isPublic: data.is_public,
    }
  }

  async getLimits(): Promise<PublishLimits> {
    const response = await this.client.get<PublicLimitsApiResponse>('/config/limits')
    const data = response.data
    const result: PublishLimits = {
      defaultExpiresIn: data.default_expires_in,
      maxFileSize: data.max_file_size,
      maxEntryFiles: data.max_entry_files,
      maxEntrySize: data.max_entry_size,
      maxSlugLength: data.max_slug_length,
      maxSummaryLength: data.max_summary_length,
    }
    if (data.max_user_entries !== undefined) result.maxUserEntries = data.max_user_entries
    if (data.max_user_files !== undefined) result.maxUserFiles = data.max_user_files
    if (data.max_user_storage_bytes !== undefined) result.maxUserStorageBytes = data.max_user_storage_bytes
    return result
  }

  async getQuota(): Promise<UserQuota> {
    const response = await this.client.get<UserQuotaApiResponse>('/auth/quota')
    const data = response.data
    return {
      usedEntries: data.used_entries,
      maxEntries: data.max_entries,
      usedFiles: data.used_files,
      maxFiles: data.max_files,
      usedStorageBytes: data.used_storage_bytes,
      maxStorageBytes: data.max_storage_bytes,
    }
  }

  async getFileContent(
    slug: string,
    fileId: number,
    options?: { version?: number | null; shareToken?: string | null },
  ): Promise<string> {
    const params: Record<string, string | number> = {}
    if (options?.version != null) params.v = options.version
    if (options?.shareToken) params.share = options.shareToken
    const response = await this.client.get<string>(
      `/entries/${slug}/files/${fileId}/content`,
      { responseType: 'text', ...(Object.keys(params).length ? { params } : {}) }
    )
    return response.data
  }

  async getFileAsBase64(
    slug: string,
    fileId: number,
    options?: { version?: number | null; shareToken?: string | null },
  ): Promise<string> {
    const params: Record<string, string | number> = {}
    if (options?.version != null) params.v = options.version
    if (options?.shareToken) params.share = options.shareToken
    const response = await this.client.get(
      `/entries/${slug}/files/${fileId}/content`,
      { responseType: 'arraybuffer', ...(Object.keys(params).length ? { params } : {}) }
    )
    const bytes = new Uint8Array(response.data)
    let binary = ''
    for (let i = 0; i < bytes.length; i++) {
      binary += String.fromCharCode(bytes[i])
    }
    return btoa(binary)
  }

  downloadFile(slug: string, fileId: number): string {
    return `${API_BASE}/entries/${slug}/files/${fileId}`
  }

  // --- Star API --- //

  star = async (slug: string): Promise<StarApiResponse> => {
    const response = await this.client.post<StarApiResponse>(`/entries/${slug}/star`)
    return response.data
  }

  async unstar(slug: string): Promise<{ star_count: number; is_starred: boolean }> {
    const response = await this.client.delete<{ star_count: number; is_starred: boolean }>(`/entries/${slug}/star`)
    return response.data
  }

  private transformTombstone(item: TombstoneItemResponse): StarItem {
    const t = item.tombstone
    return {
      type: 'tombstone',
      id: item.entry_id,
      slug: item.slug,
      title: t.title,
      deletedBy: t.deleted_by,
      deletedAt: t.deleted_at,
      reason: t.reason,
    }
  }

  private transformStarEntry(item: StarListItemResponse): StarItem {
    return {
      type: 'entry',
      id: item.entry_id,
      slug: item.slug,
      summary: item.summary ?? '',
      tags: [],
      status: item.status as 'active' | 'archived',
      files: [],
      fileCount: 0,
      isPublic: item.is_public ?? true,
      ownerId: item.owner_id ?? null,
      username: item.username,
      expiresAt: item.expires_at,
      archivedAt: item.archived_at ?? null,
      createdAt: item.starred_at,
      teamId: item.team_id ?? null,
      team: item.team ? { slug: item.team.slug, name: item.team.name } : null,
      teams: item.teams
        ? item.teams.map(t => ({ slug: t.slug, name: t.name }))
        : (item.team ? [{ slug: item.team.slug, name: item.team.name }] : []),
      starCount: item.star_count ?? 0,
      isStarred: item.is_starred ?? false,
      countdown: this.transformCountdown(item.countdown),
    }
  }

  async listStars(params?: StarListParams): Promise<StarListResponse> {
    const response = await this.client.get<StarListApiResponse>('/stars', {
      params: {
        filter: params?.filter,
        page: params?.page,
        per_page: params?.perPage,
      },
    })
    return {
      items: response.data.items.map(i =>
        i.type === 'tombstone'
          ? this.transformTombstone(i)
          : this.transformStarEntry(i)
      ),
      total: response.data.total,
    }
  }

  async removeStars(entryIds: number[]): Promise<RemoveStarsResponse> {
    const response = await this.client.delete<RemoveStarsResponse>('/stars', {
      data: { entry_ids: entryIds },
    })
    return response.data
  }

  // --- Auth API --- //

  async login(username: string, password: string, captchaToken?: string): Promise<AuthResponse> {
    const response = await this.client.post<AuthApiResponse>('/auth/login', {
      username,
      password,
      captcha_token: captchaToken || null,
    })
    const data = response.data
    return {
      accessToken: data.access_token,
      tokenType: data.token_type,
      user: this.transformUser(data.user),
    }
  }

  async register(username: string, password: string, displayName?: string, captchaToken?: string): Promise<AuthResponse> {
    const response = await this.client.post<AuthApiResponse>('/auth/register', {
      username,
      password,
      display_name: displayName || null,
      captcha_token: captchaToken || null,
    })
    const data = response.data
    return {
      accessToken: data.access_token,
      tokenType: data.token_type,
      user: this.transformUser(data.user),
    }
  }

  async getMe(): Promise<User> {
    const response = await this.client.get<UserApiResponse>('/auth/me')
    return this.transformUser(response.data)
  }

  async updateProfile(displayName: string | null): Promise<User> {
    const response = await this.client.patch<UserApiResponse>('/auth/me', {
      display_name: displayName,
    })
    return this.transformUser(response.data)
  }

  async changePassword(oldPassword: string, newPassword: string): Promise<void> {
    await this.client.post('/auth/change-password', {
      old_password: oldPassword,
      new_password: newPassword,
    })
  }

  logout(): void {
    this.client.post('/auth/logout').catch(() => {})
  }

  // --- API Key management --- //

  private transformApiKey(key: ApiKeyResponse): ApiKey {
    return {
      id: key.id,
      name: key.name,
      keyPrefix: key.key_prefix,
      expiresAt: key.expires_at,
      lastUsedAt: key.last_used_at,
      lastToolName: key.last_tool_name ?? null,
      createdAt: key.created_at,
      displayLabel: key.display_label ?? null,
      agentKey: key.agent_key ?? null,
      clientType: key.client_type ?? null,
      notes: key.notes ?? null,
      defaultTeamId: key.default_team_id ?? null,
      defaultTeamSlug: key.default_team_slug ?? null,
      defaultVisibility: key.default_visibility ?? null,
      deletePolicy: key.delete_policy ?? 'any',
      scopes: key.scopes ?? null,
      stats: key.stats,
    }
  }

  async listApiKeys(): Promise<ApiKey[]> {
    const response = await this.client.get<ApiKeyListApiResponse>('/apikeys')
    return response.data.items.map(k => this.transformApiKey(k))
  }

  async createApiKey(
    name: string,
    expiresIn?: string,
    governance?: CredentialGovernancePatch,
  ): Promise<ApiKeyCreateResult> {
    const payload: Record<string, unknown> = { name }
    if (expiresIn) payload.expires_in = expiresIn
    if (governance) {
      Object.entries(governance).forEach(([k, v]) => {
        if (v !== undefined && v !== null && v !== '') {
          payload[k] = v
        }
      })
    }

    const response = await this.client.post<ApiKeyCreateResponse>('/apikeys', payload)
    const data = response.data
    return {
      id: data.id,
      name: data.name,
      key: data.key,
      keyPrefix: data.key_prefix,
      expiresAt: data.expires_at,
      createdAt: data.created_at,
    }
  }

  async updateApiKey(keyId: number, payload: CredentialGovernancePatch): Promise<ApiKey> {
    const response = await this.client.patch<ApiKeyResponse>(`/apikeys/${keyId}`, payload)
    return this.transformApiKey(response.data)
  }

  async revokeApiKey(keyId: number): Promise<void> {
    await this.client.delete(`/apikeys/${keyId}`)
  }

  async cleanupExpiredKeys(): Promise<number> {
    const response = await this.client.delete<{ deleted: number }>('/apikeys/expired')
    return response.data.deleted
  }

  // --- Share API --- //

  private transformShare(share: ShareResponse): ShareInfo {
    return {
      id: share.id,
      tokenPrefix: share.token_prefix,
      expiresAt: share.expires_at,
      maxViews: share.max_views,
      viewCount: share.view_count,
      createdBy: share.created_by,
      createdAt: share.created_at,
      revokedAt: share.revoked_at,
      pinned_version: share.pinned_version ?? null,
    }
  }

  async createShare(
    slug: string,
    data: { expires_in: string; max_views: number | null; pinned_version?: number | null },
  ): Promise<ShareCreateResult> {
    const response = await this.client.post<ShareCreateResponse>(`/entries/${slug}/shares`, data)
    const d = response.data
    return {
      id: d.id,
      tokenPrefix: d.token_prefix,
      shareUrl: d.share_url,
      expiresAt: d.expires_at,
      maxViews: d.max_views,
      viewCount: d.view_count,
      createdAt: d.created_at,
      pinned_version: d.pinned_version ?? null,
    }
  }

  async listShares(slug: string): Promise<{ shares: ShareInfo[]; total: number }> {
    const response = await this.client.get<ShareListApiResponse>(`/entries/${slug}/shares`)
    return {
      shares: response.data.shares.map(s => this.transformShare(s)),
      total: response.data.total,
    }
  }

  async revokeShares(slug: string, data: { share_ids: number[] }): Promise<{ revoked_count: number }> {
    const response = await this.client.post(`/entries/${slug}/shares/revoke`, data)
    return response.data
  }

  async getDiagramConfig(): Promise<import('./types').DiagramConfigResponse> {
    const response = await this.client.get('/config/diagram')
    return response.data
  }

  // --- Admin User API --- //

  async listUsers(params?: ListUsersParams): Promise<UserListResponse> {
    const response = await this.client.get<UserListApiResponse>('/admin/users', {
      params: {
        username: params?.username,
        page: params?.page,
        per_page: params?.perPage,
      },
    })
    return {
      items: response.data.items.map(u => this.transformUser(u)),
      total: response.data.total,
      page: response.data.page,
      perPage: response.data.per_page,
    }
  }

  async disableUser(id: number, reason?: string): Promise<User> {
    const response = await this.client.post<UserApiResponse>(
      `/admin/users/${id}/disable`,
      reason ? { reason } : undefined,
    )
    return this.transformUser(response.data)
  }

  async enableUser(id: number): Promise<User> {
    const response = await this.client.post<UserApiResponse>(`/admin/users/${id}/enable`)
    return this.transformUser(response.data)
  }

  async promoteUser(id: number): Promise<User> {
    const response = await this.client.post<UserApiResponse>(`/admin/users/${id}/promote`)
    return this.transformUser(response.data)
  }

  async demoteUser(id: number): Promise<User> {
    const response = await this.client.post<UserApiResponse>(`/admin/users/${id}/demote`)
    return this.transformUser(response.data)
  }

  async resetUserPassword(id: number, newPassword: string): Promise<{ newPassword: string }> {
    const response = await this.client.post(`/admin/users/${id}/reset-password`, {
      new_password: newPassword,
    })
    return { newPassword: response.data.new_password }
  }

  async deleteUser(id: number): Promise<void> {
    await this.client.delete(`/admin/users/${id}`)
  }

  // --- Team API --- //

  private transformTeamSummary(team: import('./types').TeamSummaryResponse): Team {
    return {
      slug: team.slug,
      name: team.name,
      memberCount: team.member_count ?? 0,
    }
  }

  private transformTeamDetail(team: TeamDetailResponse): TeamDetail {
    return {
      slug: team.slug,
      name: team.name,
      memberCount: team.member_count ?? 0,
      ownerUsername: team.owner_username,
      members: (team.members ?? []).map((m: { id: number; username: string }): TeamMemberRef => ({
        id: m.id,
        username: m.username,
      })),
    }
  }

  async listTeams(): Promise<TeamListResponse> {
    const response = await this.client.get<TeamListApiResponse>('/teams')
    return {
      owned: response.data.owned.map(t => this.transformTeamSummary(t)),
      joined: response.data.joined.map(t => this.transformTeamSummary(t)),
    }
  }

  async getTeam(slug: string): Promise<TeamDetail> {
    const response = await this.client.get<TeamDetailResponse>(`/teams/${slug}`)
    return this.transformTeamDetail(response.data)
  }

  async createTeam(name: string): Promise<TeamDetail> {
    const response = await this.client.post<TeamDetailResponse>('/teams', { name })
    return this.transformTeamDetail(response.data)
  }

  async renameTeam(slug: string, name: string): Promise<TeamDetail> {
    const response = await this.client.patch<TeamDetailResponse>(`/teams/${slug}`, { name })
    return this.transformTeamDetail(response.data)
  }

  async deleteTeam(slug: string): Promise<void> {
    await this.client.delete(`/teams/${slug}`)
  }

  async addMember(slug: string, username: string): Promise<TeamDetail> {
    const response = await this.client.post<TeamDetailResponse>(`/teams/${slug}/members`, { username })
    return this.transformTeamDetail(response.data)
  }

  async removeMember(slug: string, userId: number): Promise<TeamDetail> {
    const response = await this.client.delete<TeamDetailResponse>(`/teams/${slug}/members/${userId}`)
    return this.transformTeamDetail(response.data)
  }

  async leaveTeam(slug: string): Promise<void> {
    await this.client.post(`/teams/${slug}/leave`)
  }
}

export const api = new RecteonAPI()