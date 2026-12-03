export const CREDENTIAL_PREFIXES = {
  API_KEY: 'rc_live_',
  OAUTH_ACCESS_TOKEN: 'at_',
} as const;

export type CredentialKind = 'API_KEY' | 'OAUTH_ACCESS_TOKEN' | 'SESSION_JWT';

export interface ClassifiedCredential {
  kind: CredentialKind;
  token: string;
}

const JWT_SHAPE_RE = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;

export function classifyAuthorizationHeader(
  header: string | undefined,
): ClassifiedCredential | null {
  if (!header || !header.startsWith('Bearer ')) {
    return null;
  }

  const token = header.slice(7);
  if (!token) {
    return null;
  }

  if (token.startsWith(CREDENTIAL_PREFIXES.API_KEY)) {
    return { kind: 'API_KEY', token };
  }

  if (token.startsWith(CREDENTIAL_PREFIXES.OAUTH_ACCESS_TOKEN)) {
    return { kind: 'OAUTH_ACCESS_TOKEN', token };
  }

  if (JWT_SHAPE_RE.test(token)) {
    return { kind: 'SESSION_JWT', token };
  }

  return null;
}

export const classifyCredential = classifyAuthorizationHeader;
