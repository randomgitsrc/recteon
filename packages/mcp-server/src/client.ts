/**
 * Recteon API HTTP Client - OAuth downstream token exchange & API key auth
 */
import { AsyncLocalStorage } from 'async_hooks';
import { createHash } from 'crypto';
import { CREDENTIAL_PREFIXES } from './credential.js';
import { defaultOAuthStatePath, RecteonOAuthClientProvider } from './oauth-provider.js';
import { RecteonApiError } from './types.js';
import type {
  CopyFilesFromSpec,
  CreateEntryRequest,
  CreateEntryResponse,
  CreateRevisionRequest,
  CreateRevisionResponse,
  CreateThreadEventRequest,
  CreateThreadRequest,
  DownloadSessionCreatedResponse,
  EntryFile,
  UploadSessionCreatedResponse,
  CredentialInfo,
  EntryRawResponse,
  EntryResponse,
  ListAuditEventsParams,
  ListAuditEventsResponse,
  ListEntriesOriginFilters,
  ListEntriesResponse,
  ListRevisionsResponse,
  ListThreadsParams,
  ListThreadsResponse,
  TeamListResponse,
  ThreadMutationResponse,
  UpdateEntryMetadataRequest,
} from './types.js';

/** Tracks the active MCP tool name across async backend calls so X-Recteon-MCP-Tool is forwarded automatically. */
export const mcpToolContext = new AsyncLocalStorage<string>();

export interface ClientConfig {
  recteonUrl: string;
  oauthEnabled?: boolean;
  oauthClientId?: string;
  oauthClientSecret?: string;
  oauthRefreshToken?: string;
  oauthTokenEndpoint?: string;
  /** Canonical MCP resource URL (e.g. https://mcp.example.com/mcp) used as expected_audience. */
  oauthResourceUrl?: string;
  /**
   * Where the rotated refresh/access token state is persisted so a restart does
   * not replay an already-rotated refresh token (which the AS treats as replay
   * and answers by revoking the whole grant chain).
   * Defaults to ~/.recteon/mcp-oauth-state.json when OAuth is enabled.
   */
  oauthStatePath?: string;
  /**
   * First-party `rc_live_` API key used as the *caller* when introspecting a
   * client-provided OAuth access token. The introspection endpoint is
   * first-party-only by design (an `at_` token may not call it), so an
   * OAuth-only MCP deployment must supply this to validate inbound tokens.
   */
  apiKey?: string;
}

/** A downstream (aud=recteon-api) credential plus the identity it was minted for. */
interface DownstreamGrant {
  accessToken: string;
  expiresAt: number;
  userId: number;
  username: string;
  scopes?: string[];
}

export interface OAuthIdentity {
  id: number;
  username: string;
  scopes?: string[];
  credential?: CredentialInfo | null;
}

const MAX_RESPONSE_BYTES = 20 * 1024 * 1024;
const MAX_ERROR_BYTES = 1024 * 1024;

/** Renew this long before the downstream access token actually expires. */
const DOWNSTREAM_EXPIRY_SKEW_MS = 60_000;
const MAX_EXCHANGED_CACHE_SIZE = 500;

export class RecteonClient {
  private baseUrl: string;
  private oauthEnabled: boolean;
  private oauthClientId?: string;
  private oauthClientSecret?: string;
  private oauthRefreshToken?: string;
  private apiKey?: string;
  private oauthTokenEndpoint?: string;
  private oauthResourceUrl?: string;
  private currentGrant: DownstreamGrant | null = null;
  private exchangeInFlight: Promise<DownstreamGrant | null> | null = null;
  private introspectInFlight = new Map<string, Promise<OAuthIdentity | null>>();
  private inboundExchangeInFlight = new Map<string, Promise<DownstreamGrant | null>>();
  private exchangedGrants = new Map<string, DownstreamGrant>();
  private issuedDownstreamTokens = new Map<string, number>();
  private oauthProvider?: RecteonOAuthClientProvider;

  constructor(config: ClientConfig) {
    this.baseUrl = config.recteonUrl;
    this.oauthEnabled = config.oauthEnabled === true;
    this.oauthClientId = config.oauthClientId;
    this.oauthClientSecret = config.oauthClientSecret;
    this.oauthRefreshToken = config.oauthRefreshToken;
    this.apiKey = config.apiKey;
    this.oauthTokenEndpoint = config.oauthTokenEndpoint;
    this.oauthResourceUrl = config.oauthResourceUrl;

    if (this.oauthEnabled || this.oauthClientId) {
      const stateFilePath = this.oauthEnabled
        ? (config.oauthStatePath ?? defaultOAuthStatePath())
        : undefined;
      this.oauthProvider = new RecteonOAuthClientProvider({
        redirectUrl: undefined,
        clientMetadata: {
          client_name: 'Recteon MCP Server',
          redirect_uris: [],
        },
        clientInformation: this.oauthClientId
          ? { client_id: this.oauthClientId }
          : undefined,
        ...(stateFilePath ? { stateFilePath, clientId: this.oauthClientId } : {}),
      });
    }
  }

  getBaseUrl(): string {
    return this.baseUrl;
  }

  private async discoverTokenEndpoint(): Promise<string> {
    if (this.oauthTokenEndpoint) {
      return this.oauthTokenEndpoint;
    }

    const fallback = `${this.baseUrl}/oauth/token`;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 3000);
    try {
      const res = await fetch(`${this.baseUrl}/.well-known/oauth-authorization-server`, {
        signal: controller.signal,
      });
      if (!res.ok) {
        return fallback;
      }
      const metadata = (await res.json()) as { token_endpoint?: unknown };
      if (typeof metadata?.token_endpoint === 'string' && metadata.token_endpoint.length > 0) {
        this.oauthTokenEndpoint = metadata.token_endpoint;
        return this.oauthTokenEndpoint;
      }
      return fallback;
    } catch {
      return fallback;
    } finally {
      clearTimeout(timeout);
    }
  }

  /** Refresh token to spend on the next exchange: rotated value first, config as fallback. */
  private async currentRefreshToken(): Promise<string | undefined> {
    if (this.oauthProvider) {
      const tokens = await this.oauthProvider.tokens();
      if (tokens?.refresh_token) {
        return tokens.refresh_token;
      }
    }
    return this.oauthRefreshToken;
  }

  /**
   * Exchange the MCP Server's refresh token for an aud=recteon-api access token.
   *
   * Single-flight: concurrent callers share one in-flight exchange, because the
   * AS rotates the refresh token on every call and treats a second use of the
   * old value as replay (revoking the whole grant chain).
   */
  private async getDownstreamGrant(): Promise<DownstreamGrant | null> {
    const cached = this.currentGrant;
    if (cached && cached.expiresAt - DOWNSTREAM_EXPIRY_SKEW_MS > Date.now()) {
      return cached;
    }

    if (this.exchangeInFlight) {
      return this.exchangeInFlight;
    }

    const inFlight = (async () => {
      try {
        const granted = await this.exchangeDownstreamToken();
        this.currentGrant = granted;
        return granted;
      } finally {
        this.exchangeInFlight = null;
      }
    })();

    this.exchangeInFlight = inFlight;
    return inFlight;
  }

  private async exchangeDownstreamToken(): Promise<DownstreamGrant | null> {
    const attempted = await this.currentRefreshToken();
    if (!attempted) {
      return null;
    }
    const first = await this.postTokenRequest(attempted);
    if (first) {
      return first;
    }

    // A second process may have rotated the refresh token on disk meanwhile;
    // retrying once with the refreshed value beats replaying a dead token.
    if (!this.oauthProvider || !this.oauthProvider.stateFilePath) {
      return null;
    }
    const reloaded = await this.oauthProvider.reloadTokensFromState();
    const next = reloaded?.refresh_token;
    if (!next || next === attempted) {
      return null;
    }
    return this.postTokenRequest(next);
  }

  private async postTokenRequest(refreshToken: string): Promise<DownstreamGrant | null> {
    const tokenEndpoint = await this.discoverTokenEndpoint();
    const body = new URLSearchParams({
      grant_type: 'refresh_token',
      refresh_token: refreshToken,
    });
    if (this.oauthClientId) {
      body.set('client_id', this.oauthClientId);
    }
    if (this.oauthClientSecret) {
      body.set('client_secret', this.oauthClientSecret);
    }

    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 5000);
    try {
      const res = await fetch(tokenEndpoint, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded',
          'X-Recteon-Source': 'mcp',
        },
        body: body.toString(),
        signal: controller.signal,
      });
      clearTimeout(timeout);
      if (!res.ok) {
        return null;
      }
      const data = (await res.json()) as {
        access_token?: unknown;
        token_type?: unknown;
        expires_in?: unknown;
        refresh_token?: unknown;
        scope?: unknown;
      };
      if (typeof data?.access_token !== 'string' || data.access_token.length === 0) {
        return null;
      }

      const expiresIn = typeof data.expires_in === 'number' ? data.expires_in : 3600;
      const rotatedAccessToken = data.access_token;
      this.recordIssuedDownstreamToken(rotatedAccessToken, Date.now() + expiresIn * 1000);

      if (typeof data.refresh_token === 'string' && data.refresh_token.length > 0) {
        this.oauthRefreshToken = data.refresh_token;
      }
      if (this.oauthProvider) {
        await this.oauthProvider.saveTokens({
          access_token: rotatedAccessToken,
          token_type: typeof data.token_type === 'string' ? data.token_type : 'Bearer',
          expires_in: expiresIn,
          ...(typeof data.refresh_token === 'string' ? { refresh_token: data.refresh_token } : {}),
          ...(typeof data.scope === 'string' ? { scope: data.scope } : {}),
        });
      }

      const scopes =
        typeof data.scope === 'string'
          ? data.scope.split(/\s+/).filter(Boolean)
          : undefined;
      return {
        accessToken: rotatedAccessToken,
        expiresAt: Date.now() + expiresIn * 1000,
        userId: -1,
        username: '',
        ...(scopes ? { scopes } : {}),
      };
    } catch (e) {
      clearTimeout(timeout);
      if (e instanceof Error && e.name === 'AbortError') {
        throw new Error('Recteon connection timeout during token validation');
      }
      return null;
    }
  }

  /** Strictly validate a credential against the backend, returning its owner. */
  private async fetchUserMe(bearerToken: string): Promise<OAuthIdentity | null> {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 5000);
    try {
      const res = await fetch(`${this.baseUrl}/api/v1/auth/me`, {
        headers: { 'Authorization': `Bearer ${bearerToken}` },
        signal: controller.signal,
      });
      clearTimeout(timeout);
      if (!res.ok) {
        return null;
      }
      const user = await res.json() as {
        id: number;
        username: string;
        credential?: CredentialInfo | null;
      };
      return {
        id: user.id,
        username: user.username,
        ...(user.credential ? { credential: user.credential } : {}),
      };
    } catch (e) {
      clearTimeout(timeout);
      if (e instanceof Error && e.name === 'AbortError') {
        throw new Error('Recteon connection timeout during token validation');
      }
      return null;
    }
  }

  /**
   * Validate an inbound OAuth access token through the first-party introspection
   * endpoint.
   *
   * The token under inspection travels in the request **body**; the caller
   * authenticates with `callerToken`, which is this MCP server's own downstream
   * credential. This keeps the MCP "no pass-through" rule intact while still
   * letting the backend perform the authoritative check (signature, exp, aud,
   * iss, DB state, scope intersection). Returns null for any inactive token.
   */
  private async introspectToken(
    tokenUnderInspection: string,
    callerToken: string,
    expectedAudience?: string,
  ): Promise<OAuthIdentity | null> {
    if (tokenUnderInspection === callerToken) {
      return null;
    }

    const flightKey = createHash('sha256')
      .update(`${tokenUnderInspection}\0${expectedAudience ?? ''}\0${callerToken}`)
      .digest('hex');
    const existing = this.introspectInFlight.get(flightKey);
    if (existing) {
      return existing;
    }

    const promise = (async (): Promise<OAuthIdentity | null> => {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 5000);
      try {
        const res = await fetch(`${this.baseUrl}/api/v1/auth/oauth/introspect`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${callerToken}`,
            'X-Recteon-Source': 'mcp',
          },
          body: JSON.stringify({
            token: tokenUnderInspection,
            ...(expectedAudience ? { expected_audience: expectedAudience } : {}),
          }),
          signal: controller.signal,
        });
        clearTimeout(timeout);
        if (!res.ok) {
          return null;
        }
        const data = (await res.json()) as {
          active?: unknown;
          user_id?: unknown;
          username?: unknown;
          scopes?: unknown;
        };
        if (data?.active !== true) {
          return null;
        }
        if (typeof data.user_id !== 'number' || typeof data.username !== 'string') {
          return null;
        }
        const scopes = Array.isArray(data.scopes)
          ? data.scopes.filter((item): item is string => typeof item === 'string' && item.length > 0)
          : undefined;
        return {
          id: data.user_id,
          username: data.username,
          ...(scopes !== undefined ? { scopes } : {}),
        };
      } catch (e) {
        clearTimeout(timeout);
        if (e instanceof Error && e.name === 'AbortError') {
          throw new Error('Recteon connection timeout during token introspection');
        }
        return null;
      }
    })();

    this.introspectInFlight.set(flightKey, promise);
    try {
      return await promise;
    } finally {
      this.introspectInFlight.delete(flightKey);
    }
  }

  private recordIssuedDownstreamToken(token: string, expiresAt: number): void {
    const now = Date.now();
    if (this.issuedDownstreamTokens.size >= MAX_EXCHANGED_CACHE_SIZE) {
      for (const [key, exp] of this.issuedDownstreamTokens) {
        if (exp <= now) {
          this.issuedDownstreamTokens.delete(key);
        }
      }
      while (this.issuedDownstreamTokens.size >= MAX_EXCHANGED_CACHE_SIZE) {
        const oldest = this.issuedDownstreamTokens.keys().next().value;
        if (!oldest) break;
        this.issuedDownstreamTokens.delete(oldest);
      }
    }
    this.issuedDownstreamTokens.set(token, expiresAt);
  }

  private async exchangeInboundSubjectToken(
    subjectToken: string,
    callerToken: string,
  ): Promise<DownstreamGrant | null> {
    if (subjectToken === callerToken) {
      return null;
    }
    const cacheKey = createHash('sha256').update(subjectToken).digest('hex');
    const existing = this.inboundExchangeInFlight.get(cacheKey);
    if (existing) {
      return existing;
    }

    const promise = (async (): Promise<DownstreamGrant | null> => {
      const cached = this.exchangedGrants.get(cacheKey);
      if (cached && cached.expiresAt - DOWNSTREAM_EXPIRY_SKEW_MS > Date.now()) {
        // Re-verify inbound token state so grant/token revocation takes effect immediately
        // without minting a new downstream token row on every request.
        const stillActive = await this.introspectToken(
          subjectToken,
          callerToken,
          this.oauthResourceUrl,
        );
        if (stillActive && stillActive.id === cached.userId) {
          return cached;
        }
        this.exchangedGrants.delete(cacheKey);
        this.issuedDownstreamTokens.delete(cached.accessToken);
        return null;
      }
      if (cached) {
        this.exchangedGrants.delete(cacheKey);
      }

      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 5000);
      try {
        const res = await fetch(`${this.baseUrl}/api/v1/auth/oauth/exchange`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${callerToken}`,
            'X-Recteon-Source': 'mcp',
          },
          body: JSON.stringify({
            subject_token: subjectToken,
            ...(this.oauthResourceUrl ? { expected_audience: this.oauthResourceUrl } : {}),
          }),
          signal: controller.signal,
        });
        clearTimeout(timeout);
        if (!res.ok) {
          return null;
        }
        const data = (await res.json()) as {
          access_token?: unknown;
          expires_in?: unknown;
          user_id?: unknown;
          username?: unknown;
        };
        if (
          typeof data?.access_token !== 'string' ||
          data.access_token.length === 0 ||
          data.access_token === subjectToken ||
          typeof data.user_id !== 'number' ||
          typeof data.username !== 'string'
        ) {
          return null;
        }
        const expiresIn = typeof data.expires_in === 'number' && data.expires_in > 0 ? data.expires_in : 300;
        const grant: DownstreamGrant = {
          accessToken: data.access_token,
          expiresAt: Date.now() + expiresIn * 1000,
          userId: data.user_id,
          username: data.username,
        };
        this.recordIssuedDownstreamToken(grant.accessToken, grant.expiresAt);
        if (this.exchangedGrants.size >= MAX_EXCHANGED_CACHE_SIZE) {
          const oldestKey = this.exchangedGrants.keys().next().value;
          if (oldestKey) {
            this.exchangedGrants.delete(oldestKey);
          }
        }
        this.exchangedGrants.set(cacheKey, grant);
        return grant;
      } catch (e) {
        clearTimeout(timeout);
        if (e instanceof Error && e.name === 'AbortError') {
          throw new Error('Recteon connection timeout during token exchange');
        }
        return null;
      }
    })();

    this.inboundExchangeInFlight.set(cacheKey, promise);
    try {
      return await promise;
    } finally {
      this.inboundExchangeInFlight.delete(cacheKey);
    }
  }

  /**
   * Authenticate an inbound `at_` token.
   *
   * The inbound token is verified by the backend first (signature, exp, aud,
   * issuer and DB state) — an arbitrary `at_`-shaped string must never be
   * enough. Only then is a downstream credential obtained, and the identity it
   * resolves to must match the identity the inbound token was validated as.
   */
  async authenticateOAuthToken(
    incomingOAuthToken: string,
  ): Promise<{ id: number; username: string; downstreamToken: string } | null> {
    // The introspection endpoint is first-party-only: an `at_` token is rejected
    // there by the permission model, so the caller credential must be a `rc_live_`
    // API key. Without one, OAuth mode cannot validate inbound tokens at all —
    // fail loudly rather than appearing to work.
    if (!this.apiKey) {
      throw new Error(
        'OAuth mode requires RECTEON_API_KEY (an rc_live_ key) to introspect client tokens; ' +
          'the introspection endpoint rejects OAuth tokens as callers',
      );
    }

    const hasStaticRefresh = Boolean(await this.currentRefreshToken());
    if (!hasStaticRefresh) {
      const exchanged = await this.exchangeInboundSubjectToken(incomingOAuthToken, this.apiKey);
      if (!exchanged) {
        return null;
      }
      return {
        id: exchanged.userId,
        username: exchanged.username,
        downstreamToken: exchanged.accessToken,
      };
    }

    const grant = await this.getDownstreamGrant();
    if (!grant) {
      return null;
    }

    // MCP 2026-07-28: "The MCP server MUST NOT pass through the token it received
    // from the MCP client." So the inbound token is NEVER sent as a Bearer
    // credential. Instead this server authenticates as itself (`rc_live_` key) and
    // hands the token under inspection to the introspection endpoint in the body.
    const inboundUser = await this.introspectToken(
      incomingOAuthToken,
      this.apiKey,
      this.oauthResourceUrl,
    );
    if (!inboundUser) {
      return null;
    }

    let downstreamUser: OAuthIdentity | null =
      grant.userId >= 0 ? { id: grant.userId, username: grant.username } : null;
    if (!downstreamUser) {
      downstreamUser = await this.fetchUserMe(grant.accessToken);
      if (!downstreamUser) {
        this.currentGrant = null;
        return null;
      }
      this.currentGrant = { ...grant, userId: downstreamUser.id, username: downstreamUser.username };
    }

    if (downstreamUser.id !== inboundUser.id) {
      return null;
    }

    // Legacy single-user MCP_OAUTH_REFRESH_TOKEN guard: never allow the static
    // downstream token to exceed the inbound OAuth grant's scopes (fail closed).
    const inboundScopes = inboundUser.scopes ?? [];
    if (inboundScopes.length === 0) {
      return null;
    }
    let downstreamScopes = grant.scopes;
    if (!downstreamScopes || downstreamScopes.length === 0) {
      const inspectedDownstream = await this.introspectToken(grant.accessToken, this.apiKey);
      downstreamScopes = inspectedDownstream?.scopes;
      if (downstreamScopes && downstreamScopes.length > 0 && this.currentGrant) {
        this.currentGrant = { ...this.currentGrant, scopes: downstreamScopes };
      }
    }
    if (!downstreamScopes || downstreamScopes.length === 0) {
      return null;
    }
    const inboundScopeSet = new Set(inboundScopes);
    const withinInboundGrant = downstreamScopes.every((scope) => inboundScopeSet.has(scope));
    if (!withinInboundGrant) {
      return null;
    }

    return { id: inboundUser.id, username: inboundUser.username, downstreamToken: grant.accessToken };
  }

  /**
   * Map the credential carried in a session onto the credential sent downstream.
   * `at_` tokens are never forwarded verbatim; they are replaced by the cached
   * downstream grant (BDD-34).
   */
  private async resolveOutboundToken(userToken: string): Promise<string> {
    if (!userToken.startsWith(CREDENTIAL_PREFIXES.OAUTH_ACCESS_TOKEN)) {
      return userToken;
    }
    const issuedExpiry = this.issuedDownstreamTokens.get(userToken);
    if (issuedExpiry !== undefined) {
      if (issuedExpiry > Date.now()) {
        return userToken;
      }
      this.issuedDownstreamTokens.delete(userToken);
    }
    const grant = await this.getDownstreamGrant();
    if (!grant) {
      throw new RecteonApiError(401, 'Invalid or expired OAuth access token');
    }
    return grant.accessToken;
  }

  private buildApiError(status: number, errorText: string, fallbackText: string): RecteonApiError {
    const raw = errorText || fallbackText;
    try {
      const parsed = JSON.parse(raw) as Record<string, unknown>;
      if (parsed && typeof parsed === 'object') {
        const errorCode =
          typeof parsed.error === 'string'
            ? parsed.error
            : (typeof parsed.code === 'string' ? parsed.code : undefined);
        const details =
          parsed.details && typeof parsed.details === 'object' && !Array.isArray(parsed.details)
            ? { ...(parsed.details as Record<string, unknown>) }
            : {};
        if (parsed.current_version !== undefined && details.current_version === undefined) {
          details.current_version = parsed.current_version;
        }
        return new RecteonApiError(status, raw, {
          errorCode,
          details: Object.keys(details).length > 0 ? details : undefined,
          body: parsed,
        });
      }
    } catch {
      // Non-JSON error body
    }
    return new RecteonApiError(status, raw);
  }

  private async request<T>(
    endpoint: string,
    options: RequestInit = {},
    userToken: string,
    mcpToolName?: string,
  ): Promise<T> {
    const outboundToken = await this.resolveOutboundToken(userToken);
    const url = `${this.baseUrl}${endpoint}`;
    const effectiveToolName = mcpToolName ?? mcpToolContext.getStore();
    const extraHeaders: Record<string, string> = {};
    if (options.headers) {
      if (options.headers instanceof Headers) {
        options.headers.forEach((value, key) => {
          extraHeaders[key] = value;
        });
      } else if (Array.isArray(options.headers)) {
        for (const [key, value] of options.headers) {
          extraHeaders[key] = value;
        }
      } else {
        Object.assign(extraHeaders, options.headers);
      }
    }
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      ...extraHeaders,
      'Authorization': `Bearer ${outboundToken}`,
      'X-Recteon-Source': 'mcp',
      ...(effectiveToolName ? { 'X-Recteon-MCP-Tool': effectiveToolName } : {}),
    };

    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30000);

    try {
      const response = await fetch(url, {
        ...options,
        headers,
        signal: controller.signal,
      });

      if (!response.ok) {
        let errorText: string;
        try {
          errorText = await this.readTextWithLimit(response, controller, MAX_ERROR_BYTES, 'error response');
        } catch {
          errorText = response.statusText;
        }
        throw this.buildApiError(response.status, errorText, response.statusText);
      }

      if (response.status === 204) {
        return undefined as T;
      }

      const contentType = response.headers.get('content-type');
      if (!contentType?.includes('application/json')) {
        throw new RecteonApiError(response.status, `Expected JSON response, got ${contentType}`);
      }

      return this.readJsonWithLimit(response, controller, MAX_RESPONSE_BYTES, 'response') as Promise<T>;
    } finally {
      clearTimeout(timeout);
    }
  }

  private async readTextWithLimit(
    response: Response,
    controller: AbortController,
    maxBytes: number,
    context: string,
  ): Promise<string> {
    const contentLength = Number(response.headers.get('content-length'));
    if (Number.isFinite(contentLength) && contentLength > maxBytes) {
      controller.abort();
      throw new RecteonApiError(response.status, `响应体过大（${context}）`);
    }

    if (!response.body) {
      return await response.text();
    }

    const reader = response.body.getReader();
    const chunks: Uint8Array[] = [];
    let total = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        total += value.byteLength;
        if (total > maxBytes) {
          await reader.cancel();
          controller.abort();
          throw new RecteonApiError(response.status, `响应体过大（${context}）`);
        }
        chunks.push(value);
      }
    } finally {
      reader.releaseLock();
    }

    const buffer = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      buffer.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return new TextDecoder().decode(buffer);
  }

  private async readJsonWithLimit(
    response: Response,
    controller: AbortController,
    maxBytes: number,
    context: string,
  ): Promise<unknown> {
    return JSON.parse(await this.readTextWithLimit(response, controller, maxBytes, context));
  }

  async validateToken(token: string): Promise<{ id: number; username: string; credential?: CredentialInfo | null } | null> {
    if (token.startsWith(CREDENTIAL_PREFIXES.OAUTH_ACCESS_TOKEN)) {
      const auth = await this.authenticateOAuthToken(token);
      return auth ? { id: auth.id, username: auth.username } : null;
    }
    return this.fetchUserMe(token);
  }

  async getMe(
    userToken: string,
  ): Promise<{ id: number; username: string; credential?: CredentialInfo | null }> {
    return this.request<{ id: number; username: string; credential?: CredentialInfo | null }>(
      '/api/v1/auth/me',
      undefined,
      userToken,
    );
  }

  async createEntry(
    request: CreateEntryRequest & { primary_path?: string },
    userToken: string,
    mcpToolName?: string,
  ): Promise<CreateEntryResponse> {
    return this.request<CreateEntryResponse>('/api/v1/entries', {
      method: 'POST',
      body: JSON.stringify(request),
    }, userToken, mcpToolName);
  }

  async appendFiles(
    slug: string,
    files: Array<{ filename: string; path?: string; content: Buffer }>,
    opts: { idempotency_key?: string; path_prefix?: string; copy_files_from?: CopyFilesFromSpec } | undefined,
    userToken: string,
    mcpToolName = 'append_files',
  ): Promise<EntryResponse> {
    const outboundToken = await this.resolveOutboundToken(userToken);
    const url = `${this.baseUrl}/api/v1/entries/${encodeURIComponent(slug)}/files`;
    const effectiveToolName = mcpToolName ?? mcpToolContext.getStore();

    const form = new FormData();
    if (opts?.path_prefix) {
      form.append('path_prefix', opts.path_prefix);
    }
    if (opts?.copy_files_from) {
      form.append('copy_files_from', JSON.stringify(opts.copy_files_from));
    }
    for (const f of files) {
      const blob = new Blob([new Uint8Array(f.content)]);
      form.append('files', blob, f.filename);
      if (f.path) {
        form.append('file_paths', f.path);
      }
    }

    const headers: Record<string, string> = {
      'Authorization': `Bearer ${outboundToken}`,
      'X-Recteon-Source': 'mcp',
      ...(effectiveToolName ? { 'X-Recteon-MCP-Tool': effectiveToolName } : {}),
      ...(opts?.idempotency_key ? { 'Idempotency-Key': opts.idempotency_key } : {}),
    };

    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 60000);
    try {
      const response = await fetch(url, {
        method: 'POST',
        headers,
        body: form,
        signal: controller.signal,
      });

      if (!response.ok) {
        let errorText: string;
        try {
          errorText = await this.readTextWithLimit(response, controller, MAX_ERROR_BYTES, 'error response');
        } catch {
          errorText = response.statusText;
        }
        throw new RecteonApiError(response.status, errorText || response.statusText);
      }

      const contentType = response.headers.get('content-type');
      if (!contentType?.includes('application/json')) {
        throw new RecteonApiError(response.status, `Expected JSON response, got ${contentType}`);
      }

      return this.readJsonWithLimit(response, controller, MAX_RESPONSE_BYTES, 'response') as Promise<EntryResponse>;
    } finally {
      clearTimeout(timeout);
    }
  }

  async appendFilesJson(
    slug: string,
    body: { files?: EntryFile[]; copy_files_from?: CopyFilesFromSpec },
    opts: { idempotency_key?: string } | undefined,
    userToken: string,
    mcpToolName = 'append_files',
  ): Promise<EntryResponse> {
    const outboundToken = await this.resolveOutboundToken(userToken);
    const url = `${this.baseUrl}/api/v1/entries/${encodeURIComponent(slug)}/files`;
    const effectiveToolName = mcpToolName ?? mcpToolContext.getStore();
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${outboundToken}`,
      'X-Recteon-Source': 'mcp',
      ...(effectiveToolName ? { 'X-Recteon-MCP-Tool': effectiveToolName } : {}),
      ...(opts?.idempotency_key ? { 'Idempotency-Key': opts.idempotency_key } : {}),
    };

    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 60000);
    try {
      const response = await fetch(url, {
        method: 'POST',
        headers,
        body: JSON.stringify(body),
        signal: controller.signal,
      });

      if (!response.ok) {
        let errorText: string;
        try {
          errorText = await this.readTextWithLimit(response, controller, MAX_ERROR_BYTES, 'error response');
        } catch {
          errorText = response.statusText;
        }
        throw new RecteonApiError(response.status, errorText || response.statusText);
      }

      const contentType = response.headers.get('content-type');
      if (!contentType?.includes('application/json')) {
        throw new RecteonApiError(response.status, `Expected JSON response, got ${contentType}`);
      }

      return this.readJsonWithLimit(response, controller, MAX_RESPONSE_BYTES, 'response') as Promise<EntryResponse>;
    } finally {
      clearTimeout(timeout);
    }
  }

  async createUploadSession(
    slug: string,
    opts: { ttl_seconds?: number; max_requests?: number } | undefined,
    userToken: string,
    mcpToolName?: string,
  ): Promise<UploadSessionCreatedResponse> {
    return this.request<UploadSessionCreatedResponse>(
      `/api/v1/entries/${encodeURIComponent(slug)}/upload-sessions`,
      {
        method: 'POST',
        body: JSON.stringify(opts ?? {}),
      },
      userToken,
      mcpToolName,
    );
  }

  async createDownloadSession(
    slug: string,
    opts: { ttl_seconds?: number; max_requests?: number } | undefined,
    userToken: string,
    mcpToolName?: string,
  ): Promise<DownloadSessionCreatedResponse> {
    return this.request<DownloadSessionCreatedResponse>(
      `/api/v1/entries/${encodeURIComponent(slug)}/download-sessions`,
      {
        method: 'POST',
        body: JSON.stringify(opts ?? {}),
      },
      userToken,
      mcpToolName,
    );
  }

  async getEntry(
    slug: string,
    userToken: string,
    opts?: { includeAudit?: boolean; version?: number; mcpToolName?: string },
  ): Promise<EntryResponse> {
    const params = new URLSearchParams();
    if (opts?.includeAudit) params.set('include_audit', 'true');
    if (opts?.version !== undefined) params.set('v', String(opts.version));
    const qs = params.toString();
    return this.request<EntryResponse>(
      `/api/v1/entries/${encodeURIComponent(slug)}${qs ? `?${qs}` : ''}`,
      undefined,
      userToken,
      opts?.mcpToolName,
    );
  }

  async resolvePinnedRevision(
    entryUid: string,
    version: number,
    opts?: { host?: string; userToken?: string; shareToken?: string; mcpToolName?: string },
  ): Promise<EntryResponse> {
    const base = (opts?.host || this.baseUrl).replace(/\/$/, '');
    const params = new URLSearchParams();
    if (opts?.shareToken) params.set('share', opts.shareToken);
    const qs = params.toString();
    const endpoint = `/api/v1/r/${encodeURIComponent(entryUid)}/${encodeURIComponent(String(version))}${qs ? `?${qs}` : ''}`;

    if (opts?.userToken && (!opts.host || base === this.baseUrl.replace(/\/$/, ''))) {
      return this.request<EntryResponse>(endpoint, undefined, opts.userToken, opts?.mcpToolName);
    }

    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30000);
    try {
      const response = await fetch(`${base}${endpoint}`, {
        headers: { 'X-Recteon-Source': 'mcp' },
        redirect: 'manual',
        signal: controller.signal,
      });
      if (!response.ok) {
        let errorText: string;
        try {
          errorText = await this.readTextWithLimit(response, controller, MAX_ERROR_BYTES, 'error response');
        } catch {
          errorText = response.statusText;
        }
        throw this.buildApiError(response.status, errorText, response.statusText);
      }
      const contentType = response.headers.get('content-type') || '';
      if (!contentType.includes('application/json')) {
        throw new Error(`无法识别为 Recteon entry（host=${base}, entry_uid=${entryUid}, version=${version}）`);
      }
      return await this.readJsonWithLimit(
        response,
        controller,
        MAX_RESPONSE_BYTES,
        `host=${base}, entry_uid=${entryUid}, version=${version}`,
      ) as EntryResponse;
    } finally {
      clearTimeout(timeout);
    }
  }

  async listRevisions(
    slug: string,
    userToken: string,
    opts?: { limit?: number; offset?: number; mcpToolName?: string },
  ): Promise<ListRevisionsResponse> {
    const params = new URLSearchParams();
    if (opts?.limit !== undefined) params.set('limit', String(opts.limit));
    if (opts?.offset !== undefined) params.set('offset', String(opts.offset));
    const qs = params.toString();
    return this.request<ListRevisionsResponse>(
      `/api/v1/entries/${encodeURIComponent(slug)}/revisions${qs ? `?${qs}` : ''}`,
      undefined,
      userToken,
      opts?.mcpToolName,
    );
  }

  async createRevision(
    slug: string,
    payload: CreateRevisionRequest,
    opts: { if_match?: string; idempotency_key?: string } | undefined,
    userToken: string,
    mcpToolName = 'update_entry',
  ): Promise<CreateRevisionResponse> {
    const headers: Record<string, string> = {};
    if (opts?.if_match) headers['If-Match'] = opts.if_match;
    if (opts?.idempotency_key) headers['Idempotency-Key'] = opts.idempotency_key;
    return this.request<CreateRevisionResponse>(
      `/api/v1/entries/${encodeURIComponent(slug)}/revisions`,
      {
        method: 'POST',
        headers,
        body: JSON.stringify(payload),
      },
      userToken,
      mcpToolName,
    );
  }

  async createRevisionMultipart(
    slug: string,
    manifest: CreateRevisionRequest,
    files: Array<{ filename: string; path: string; content: Buffer }>,
    opts: { if_match?: string; idempotency_key?: string } | undefined,
    userToken: string,
    mcpToolName = 'update_entry',
  ): Promise<CreateRevisionResponse> {
    const outboundToken = await this.resolveOutboundToken(userToken);
    const url = `${this.baseUrl}/api/v1/entries/${encodeURIComponent(slug)}/revisions`;
    const effectiveToolName = mcpToolName ?? mcpToolContext.getStore();

    const form = new FormData();
    form.append('manifest', JSON.stringify(manifest));
    for (const f of files) {
      const blob = new Blob([new Uint8Array(f.content)]);
      form.append('files', blob, f.filename);
      form.append('file_paths', f.path);
    }

    const headers: Record<string, string> = {
      'Authorization': `Bearer ${outboundToken}`,
      'X-Recteon-Source': 'mcp',
      ...(effectiveToolName ? { 'X-Recteon-MCP-Tool': effectiveToolName } : {}),
      ...(opts?.if_match ? { 'If-Match': opts.if_match } : {}),
      ...(opts?.idempotency_key ? { 'Idempotency-Key': opts.idempotency_key } : {}),
    };

    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 60000);
    try {
      const response = await fetch(url, {
        method: 'POST',
        headers,
        body: form,
        signal: controller.signal,
      });

      if (!response.ok) {
        let errorText: string;
        try {
          errorText = await this.readTextWithLimit(response, controller, MAX_ERROR_BYTES, 'error response');
        } catch {
          errorText = response.statusText;
        }
        throw this.buildApiError(response.status, errorText, response.statusText);
      }

      const contentType = response.headers.get('content-type');
      if (!contentType?.includes('application/json')) {
        throw new RecteonApiError(response.status, `Expected JSON response, got ${contentType}`);
      }

      return await this.readJsonWithLimit(response, controller, MAX_RESPONSE_BYTES, 'response') as CreateRevisionResponse;
    } finally {
      clearTimeout(timeout);
    }
  }

  async updateEntryMetadata(
    slug: string,
    payload: UpdateEntryMetadataRequest,
    userToken: string,
    mcpToolName = 'update_entry',
  ): Promise<EntryResponse> {
    return this.request<EntryResponse>(
      `/api/v1/entries/${encodeURIComponent(slug)}`,
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      },
      userToken,
      mcpToolName,
    );
  }

  async listThreads(
    slug: string,
    userToken: string,
    params?: ListThreadsParams,
    mcpToolName = 'list_threads',
  ): Promise<ListThreadsResponse> {
    const qs = new URLSearchParams();
    if (params?.status) qs.set('status', params.status);
    if (params?.cursor) qs.set('cursor', params.cursor);
    if (params?.version !== undefined) qs.set('version', String(params.version));
    if (params?.include_events !== undefined) qs.set('include_events', String(params.include_events));
    if (params?.limit !== undefined) qs.set('limit', String(params.limit));
    const query = qs.toString();
    return this.request<ListThreadsResponse>(
      `/api/v1/entries/${encodeURIComponent(slug)}/threads${query ? `?${query}` : ''}`,
      undefined,
      userToken,
      mcpToolName,
    );
  }

  async createThread(
    slug: string,
    payload: CreateThreadRequest,
    opts: { idempotency_key?: string } | undefined,
    userToken: string,
    mcpToolName = 'post_feedback',
  ): Promise<ThreadMutationResponse> {
    const headers: Record<string, string> = {};
    const idem = opts?.idempotency_key ?? payload.idempotency_key;
    if (idem) headers['Idempotency-Key'] = idem;
    return this.request<ThreadMutationResponse>(
      `/api/v1/entries/${encodeURIComponent(slug)}/threads`,
      {
        method: 'POST',
        headers,
        body: JSON.stringify(payload),
      },
      userToken,
      mcpToolName,
    );
  }

  async createThreadEvent(
    slug: string,
    threadId: number,
    payload: CreateThreadEventRequest,
    opts: { idempotency_key?: string } | undefined,
    userToken: string,
    mcpToolName = 'post_feedback',
  ): Promise<ThreadMutationResponse> {
    const headers: Record<string, string> = {};
    const idem = opts?.idempotency_key ?? payload.idempotency_key;
    if (idem) headers['Idempotency-Key'] = idem;
    return this.request<ThreadMutationResponse>(
      `/api/v1/entries/${encodeURIComponent(slug)}/threads/${encodeURIComponent(String(threadId))}/events`,
      {
        method: 'POST',
        headers,
        body: JSON.stringify(payload),
      },
      userToken,
      mcpToolName,
    );
  }

  async listEntries(
    userToken: string,
    page = 1,
    perPage = 20,
    query?: string,
    tags?: string[],
    status?: string,
    originFilters?: ListEntriesOriginFilters,
  ): Promise<ListEntriesResponse> {
    const params = new URLSearchParams();
    params.append('page', page.toString());
    params.append('per_page', perPage.toString());
    if (query) params.append('q', query);
    if (tags?.length) {
      params.append('tags', tags.join(','));
    }
    if (status) params.append('status', status);
    if (originFilters?.created_by_agent) params.append('created_by_agent', originFilters.created_by_agent);
    if (originFilters?.client_type) params.append('client_type', originFilters.client_type);
    const authType = originFilters?.auth_type ?? originFilters?.created_by_auth_type;
    if (authType) params.append('auth_type', authType);
    if (originFilters?.created_by_credential_id !== undefined) {
      params.append('created_by_credential_id', String(originFilters.created_by_credential_id));
    }
    if (originFilters?.team) {
      params.append('team', originFilters.team);
    }
    if (originFilters?.sort) {
      params.append('sort', originFilters.sort);
    }
    return this.request<ListEntriesResponse>(`/api/v1/entries?${params}`, undefined, userToken);
  }

  async listAuditEvents(
    userToken: string,
    filters?: ListAuditEventsParams,
    mcpToolName?: string,
  ): Promise<ListAuditEventsResponse> {
    const params = new URLSearchParams();
    if (filters?.entry_slug) params.append('entry_slug', filters.entry_slug);
    if (filters?.agent_key) params.append('agent_key', filters.agent_key);
    if (filters?.action) params.append('action', filters.action);
    if (filters?.limit !== undefined) params.append('limit', String(filters.limit));
    if (filters?.offset !== undefined) params.append('offset', String(filters.offset));
    const qs = params.toString();
    return this.request<ListAuditEventsResponse>(
      `/api/v1/entries/audit-events${qs ? `?${qs}` : ''}`,
      undefined,
      userToken,
      mcpToolName,
    );
  }

  async deleteEntry(slug: string, userToken: string, mcpToolName?: string): Promise<void> {
    await this.request<void>(`/api/v1/entries/${slug}`, {
      method: 'DELETE',
    }, userToken, mcpToolName);
  }

  async listTeams(userToken: string, mcpToolName?: string): Promise<TeamListResponse> {
    return this.request<TeamListResponse>('/api/v1/teams', undefined, userToken, mcpToolName);
  }

  async ping(): Promise<boolean> {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 3000);
    try {
      const res = await fetch(`${this.baseUrl}/health`, { signal: controller.signal });
      clearTimeout(timeout);
      return res.ok;
    } catch {
      clearTimeout(timeout);
      return false;
    }
  }

  async fetchEntryRaw(
    host: string,
    slug: string,
    opts?: { shareToken?: string; file?: string; metadataOnly?: boolean; version?: number; timeoutMs?: number },
  ): Promise<EntryRawResponse> {
    const base = host.replace(/\/$/, '');
    const params = new URLSearchParams({ purify: 'true' });
    if (opts?.shareToken) params.set('share', opts.shareToken);
    if (opts?.metadataOnly) params.set('metadata_only', 'true');
    if (opts?.file) params.set('file', opts.file);
    if (opts?.version !== undefined) params.set('v', String(opts.version));
    const url = `${base}/api/v1/entries/${encodeURIComponent(slug)}/raw?${params}`;

    const controller = new AbortController();
    const timeoutMs = opts?.timeoutMs ?? 30000;
    const timeout = setTimeout(() => controller.abort(), timeoutMs);

    try {
      const response = await fetch(url, {
        headers: { 'X-Recteon-Source': 'mcp' },
        redirect: 'manual',
        signal: controller.signal,
      });

      if (!response.ok) {
        throw new RecteonApiError(response.status, response.statusText);
      }

      const contentType = response.headers.get('content-type') || '';
      if (!contentType.includes('application/json')) {
        throw new Error(`无法识别为 Recteon entry（host=${base}, slug=${slug}）`);
      }

      const data = await this.readJsonWithLimit(
        response,
        controller,
        MAX_RESPONSE_BYTES,
        `host=${base}, slug=${slug}`,
      );
      this.assertRawResponse(data, base, slug);
      return data as EntryRawResponse;
    } finally {
      clearTimeout(timeout);
    }
  }

  async fetchEntryRawAuthenticated(
    slug: string,
    userToken: string,
    opts?: { file?: string; metadataOnly?: boolean; version?: number },
  ): Promise<EntryRawResponse> {
    const params = new URLSearchParams({ purify: 'true' });
    if (opts?.metadataOnly) params.set('metadata_only', 'true');
    if (opts?.file) params.set('file', opts.file);
    if (opts?.version !== undefined) params.set('v', String(opts.version));
    return this.request<EntryRawResponse>(
      `/api/v1/entries/${encodeURIComponent(slug)}/raw?${params}`,
      { redirect: 'manual' },
      userToken,
    );
  }

  private assertRawResponse(data: unknown, host: string, slug: string): void {
    const obj = data as Record<string, unknown> | null;
    if (
      !obj ||
      typeof obj !== 'object' ||
      typeof obj.slug !== 'string' ||
      typeof obj.summary !== 'string' ||
      !Array.isArray(obj.files)
    ) {
      throw new Error(`无法识别为 Recteon entry（host=${host}, slug=${slug}）`);
    }
  }
}
