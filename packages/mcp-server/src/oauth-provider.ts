import { chmodSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'fs';
import { dirname, join } from 'path';
import type { OAuthClientProvider } from '@modelcontextprotocol/sdk/client/auth.js';
import type {
  OAuthClientInformationMixed,
  OAuthClientMetadata,
  OAuthTokens,
} from '@modelcontextprotocol/sdk/shared/auth.js';

export interface RecteonOAuthClientProviderOptions {
  redirectUrl: string | URL | undefined;
  clientMetadata: OAuthClientMetadata;
  clientInformation?: OAuthClientInformationMixed;
  initialTokens?: OAuthTokens;
  onRedirect?: (url: URL) => void | Promise<void>;
  /**
   * When set, tokens are persisted to (and restored from) this JSON file so a
   * rotated refresh token survives a process restart. Omit for memory-only use.
   */
  stateFilePath?: string;
  /** When set, persisted tokens minted for a different client_id are ignored. */
  clientId?: string;
  onPersistError?: (error: unknown) => void;
}

const STATE_FILE_VERSION = 1;

interface PersistedOAuthState {
  version: number;
  client_id?: string;
  access_token: string;
  token_type: string;
  refresh_token?: string;
  scope?: string;
  expires_at?: number;
  updated_at: string;
}

/** Default state file (lives next to the MCP config file, never in the repo). */
export function defaultOAuthStatePath(): string {
  const home = process.env.HOME || process.env.USERPROFILE || '/tmp';
  return join(home, '.recteon', 'mcp-oauth-state.json');
}

export class RecteonOAuthClientProvider implements OAuthClientProvider {
  private readonly _redirectUrl: string | URL | undefined;
  private readonly _clientMetadata: OAuthClientMetadata;
  private readonly _onRedirect?: (url: URL) => void | Promise<void>;
  private readonly _stateFilePath?: string;
  private readonly _clientId?: string;
  private readonly _onPersistError?: (error: unknown) => void;
  private _clientInformation?: OAuthClientInformationMixed;
  private _tokens?: OAuthTokens;
  private _codeVerifier?: string;

  constructor(options: RecteonOAuthClientProviderOptions) {
    this._redirectUrl = options.redirectUrl;
    this._clientMetadata = options.clientMetadata;
    this._clientInformation = options.clientInformation;
    this._tokens = options.initialTokens;
    this._onRedirect = options.onRedirect;
    this._stateFilePath = options.stateFilePath;
    this._clientId = options.clientId;
    this._onPersistError = options.onPersistError;
    if (this._stateFilePath) {
      const restored = this.readPersistedState();
      if (restored) {
        this._tokens = restored;
      }
    }
  }

  /** Absolute path of the persisted token state file, if persistence is enabled. */
  get stateFilePath(): string | undefined {
    return this._stateFilePath;
  }

  private readPersistedState(): OAuthTokens | undefined {
    const filePath = this._stateFilePath;
    if (!filePath || !existsSync(filePath)) {
      return undefined;
    }
    let parsed: PersistedOAuthState;
    try {
      parsed = JSON.parse(readFileSync(filePath, 'utf-8')) as PersistedOAuthState;
    } catch {
      return undefined;
    }
    if (!parsed || typeof parsed.access_token !== 'string' || parsed.access_token.length === 0) {
      return undefined;
    }
    if (this._clientId && parsed.client_id && parsed.client_id !== this._clientId) {
      return undefined;
    }
    const restored: OAuthTokens = {
      access_token: parsed.access_token,
      token_type: typeof parsed.token_type === 'string' ? parsed.token_type : 'Bearer',
    };
    if (typeof parsed.refresh_token === 'string' && parsed.refresh_token.length > 0) {
      restored.refresh_token = parsed.refresh_token;
    }
    if (typeof parsed.scope === 'string' && parsed.scope.length > 0) {
      restored.scope = parsed.scope;
    }
    if (typeof parsed.expires_at === 'number' && Number.isFinite(parsed.expires_at)) {
      restored.expires_in = Math.floor((parsed.expires_at - Date.now()) / 1000);
    }
    return restored;
  }

  private persistTokens(tokens: OAuthTokens): void {
    const filePath = this._stateFilePath;
    if (!filePath) {
      return;
    }
    const payload: PersistedOAuthState = {
      version: STATE_FILE_VERSION,
      ...(this._clientId ? { client_id: this._clientId } : {}),
      access_token: tokens.access_token,
      token_type: tokens.token_type ?? 'Bearer',
      ...(tokens.refresh_token ? { refresh_token: tokens.refresh_token } : {}),
      ...(tokens.scope ? { scope: tokens.scope } : {}),
      ...(typeof tokens.expires_in === 'number' && Number.isFinite(tokens.expires_in)
        ? { expires_at: Date.now() + tokens.expires_in * 1000 }
        : {}),
      updated_at: new Date().toISOString(),
    };
    try {
      mkdirSync(dirname(filePath), { recursive: true });
      const tmpPath = `${filePath}.tmp`;
      writeFileSync(tmpPath, `${JSON.stringify(payload, null, 2)}\n`, { encoding: 'utf-8', mode: 0o600 });
      writeFileSync(filePath, readFileSync(tmpPath));
      rmSync(tmpPath, { force: true });
      chmodSync(filePath, 0o600);
    } catch (error) {
      this._onPersistError?.(error);
    }
  }

  get redirectUrl(): string | URL | undefined {
    return this._redirectUrl;
  }

  get clientMetadata(): OAuthClientMetadata {
    return this._clientMetadata;
  }

  async clientInformation(): Promise<OAuthClientInformationMixed | undefined> {
    return this._clientInformation;
  }

  async saveClientInformation(clientInformation: OAuthClientInformationMixed): Promise<void> {
    this._clientInformation = clientInformation;
  }

  async tokens(): Promise<OAuthTokens | undefined> {
    return this._tokens;
  }

  /**
   * Re-read the persisted state from disk (no-op without `stateFilePath`).
   * Another process may have rotated the refresh token since we loaded it.
   */
  async reloadTokensFromState(): Promise<OAuthTokens | undefined> {
    const restored = this.readPersistedState();
    if (restored) {
      this._tokens = restored;
    }
    return this._tokens;
  }

  async saveTokens(tokens: OAuthTokens): Promise<void> {
    this._tokens = tokens;
    this.persistTokens(tokens);
  }

  async redirectToAuthorization(authorizationUrl: URL): Promise<void> {
    if (this._onRedirect) {
      await this._onRedirect(authorizationUrl);
    }
  }

  async saveCodeVerifier(codeVerifier: string): Promise<void> {
    this._codeVerifier = codeVerifier;
  }

  async codeVerifier(): Promise<string> {
    if (!this._codeVerifier) {
      throw new Error('PKCE code verifier not initialized');
    }
    return this._codeVerifier;
  }

  async invalidateCredentials(
    scope: 'all' | 'client' | 'tokens' | 'verifier' | 'discovery',
  ): Promise<void> {
    if (scope === 'all' || scope === 'tokens') {
      this._tokens = undefined;
    }
    if (scope === 'all' || scope === 'client') {
      this._clientInformation = undefined;
    }
    if (scope === 'all' || scope === 'verifier') {
      this._codeVerifier = undefined;
    }
  }
}
