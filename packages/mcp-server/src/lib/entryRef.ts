export class EntryRefError extends Error {}

export interface EntryRef {
  kind: 'url' | 'slug';
  host: string;
  slug: string;
  shareToken?: string;
  entryUid?: string;
  version?: number;
}

export interface EntryRefConfig {
  recteonUrl: string;
  publicUrl?: string;
}

const HTTP_LOCALHOST = new Set(['localhost', '127.0.0.1', '::1']);

function extractTrustedOrigins(config: EntryRefConfig): Set<string> {
  const origins = new Set<string>();
  for (const candidate of [config.recteonUrl, config.publicUrl]) {
    if (!candidate) continue;
    try {
      origins.add(new URL(candidate).origin);
    } catch {
      // Ignore malformed optional URL
    }
  }
  return origins;
}

/**
 * Returns true when `parsed` points to this configured Recteon instance
 * (bare slug, internal `recteonUrl`, or trusted `publicUrl`).
 */
export function isTrustedEntryOrigin(parsed: EntryRef, config: EntryRefConfig): boolean {
  if (parsed.kind === 'slug') {
    return true;
  }
  const trustedOrigins = extractTrustedOrigins(config);
  try {
    return trustedOrigins.has(new URL(parsed.host).origin);
  } catch {
    return false;
  }
}

function parseVersionParam(raw: string | null): number | undefined {
  if (!raw || !raw.trim()) return undefined;
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) return undefined;
  const parsed = Number.parseInt(trimmed, 10);
  return Number.isSafeInteger(parsed) && parsed >= 1 ? parsed : undefined;
}

export function parseEntryRef(ref: string, config: EntryRefConfig): EntryRef {
  const input = ref.trim();
  if (!input) {
    throw new EntryRefError('无法识别为 Recteon 链接或 slug');
  }

  if (!input.includes('://') && !input.includes('/')) {
    return {
      kind: 'slug',
      host: config.recteonUrl.replace(/\/$/, ''),
      slug: input,
    };
  }

  // Allow relative pinned link path `/r/{entry_uid}/{n}` against configured recteonUrl
  if (!input.includes('://') && input.startsWith('/')) {
    const base = (config.publicUrl || config.recteonUrl).replace(/\/$/, '');
    return parseEntryRef(`${base}${input}`, config);
  }

  let url: URL;
  try {
    url = new URL(input);
  } catch {
    throw new EntryRefError('无法识别为 Recteon 链接或 slug');
  }

  const trustedOrigins = extractTrustedOrigins(config);
  const isTrusted = trustedOrigins.has(url.origin);

  if (url.protocol === 'http:') {
    if (!HTTP_LOCALHOST.has(url.hostname) && !isTrusted) {
      throw new EntryRefError(`不支持的 host：http 仅允许 localhost/127.0.0.1`);
    }
  } else if (url.protocol !== 'https:') {
    throw new EntryRefError(`协议不支持：${url.protocol.replace(/:$/, '')}`);
  }

  const rawPath = input.slice(input.indexOf(url.host) + url.host.length);
  if (rawPath.includes('..')) {
    throw new EntryRefError('无法识别为 Recteon 链接');
  }

  const shareToken = url.searchParams.get('share') || undefined;
  const queryVersion = parseVersionParam(url.searchParams.get('v'));

  const pathname = url.pathname.replace(/\/+$/, '');

  // Pinned revision links: /r/{entry_uid}/{n} or /api/v1/r/{entry_uid}/{n}
  const pinnedMatch = pathname.match(/^(?:\/api\/v1)?\/r\/([^/]+)\/(\d+)$/);
  if (pinnedMatch) {
    const entryUid = decodeURIComponent(pinnedMatch[1]);
    const pinnedVersion = Number.parseInt(pinnedMatch[2], 10);
    if (!entryUid || !Number.isSafeInteger(pinnedVersion) || pinnedVersion < 1) {
      throw new EntryRefError('无法识别为 Recteon 固定版本链接');
    }
    const result: EntryRef = {
      kind: 'url',
      host: url.origin,
      slug: '',
      entryUid,
      version: pinnedVersion,
    };
    if (shareToken) result.shareToken = shareToken;
    return result;
  }

  let slug: string;
  if (pathname.startsWith('/api/v1/entries/')) {
    const rest = pathname.slice('/api/v1/entries/'.length);
    if (!rest.endsWith('/raw') || !rest) {
      throw new EntryRefError('无法识别为 Recteon 链接');
    }
    slug = rest.slice(0, -'/raw'.length);
  } else if (pathname.endsWith('/raw')) {
    slug = pathname.slice(0, -'/raw'.length).replace(/^\/+/, '');
  } else {
    const seg = pathname.slice(1);
    if (!seg || seg.includes('/')) {
      throw new EntryRefError('无法识别为 Recteon 链接');
    }
    slug = seg;
  }

  if (!slug) {
    throw new EntryRefError('无法识别为 Recteon 链接');
  }

  const result: EntryRef = {
    kind: 'url',
    host: url.origin,
    slug,
  };
  if (shareToken) result.shareToken = shareToken;
  if (queryVersion !== undefined) result.version = queryVersion;
  return result;
}
