"""Client ID Metadata Documents (CIMD) resolver with SSRF protection.

Implements draft-ietf-oauth-client-id-metadata-document / MCP CIMD support
(including ChatGPT's SEP-3149 transition handling of both plural
``token_endpoint_auth_methods_supported`` and singular
``token_endpoint_auth_method``).

Verified CIMD metadata is cached briefly in memory and upserted into the
``oauth_clients`` table so downstream stateful token verification
(``resolve_access_token``), user grant listings, and admin client revocation
continue to work uniformly.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from recteon.models import OAuthClient
from recteon.oauth.store import OAuthStore

MAX_CIMD_URL_LENGTH = 512
MAX_CIMD_BODY_BYTES = 65_536
CIMD_FETCH_TIMEOUT_SECONDS = 5.0
CIMD_CACHE_TTL_SECONDS = 300.0
MAX_CIMD_CACHE_ENTRIES = 256
SUPPORTED_CIMD_AUTH_METHODS = frozenset({"none"})

_FORBIDDEN_HOST_SUFFIXES = (".local", ".internal", ".localhost")
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

_cimd_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def clear_cimd_cache() -> None:
    """Clear the in-process CIMD metadata cache (primarily for tests)."""
    _cimd_cache.clear()


def is_valid_redirect_uri(uri: str) -> bool:
    """Validate an OAuth redirect URI (HTTPS or loopback HTTP, no fragment)."""
    if not isinstance(uri, str) or not uri or len(uri) > 2048:
        return False
    parsed = urlparse(uri)
    if parsed.fragment:
        return False
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    if scheme == "https":
        return True
    return scheme == "http" and host in _LOOPBACK_HOSTS


def is_cimd_client_id(client_id: str) -> bool:
    """Return True if ``client_id`` has the shape of an HTTPS CIMD URL."""
    if not isinstance(client_id, str) or len(client_id) > MAX_CIMD_URL_LENGTH:
        return False
    parsed = urlparse(client_id)
    if parsed.scheme.lower() != "https":
        return False
    if not parsed.hostname or parsed.username or parsed.password:
        return False
    if parsed.fragment:
        return False
    return bool(parsed.path) and parsed.path != "/"


def _assert_safe_public_host(hostname: str, allowed_hosts: list[str] | None = None) -> None:
    host = hostname.strip().lower().rstrip(".")
    if not host:
        raise ValueError("CIMD host is empty")
    if host in _LOOPBACK_HOSTS or any(host.endswith(suffix) for suffix in _FORBIDDEN_HOST_SUFFIXES):
        raise ValueError(f"CIMD host is not allowed: {host}")

    if allowed_hosts:
        normalized_allow = {h.strip().lower().rstrip(".") for h in allowed_hosts if h.strip()}
        if host not in normalized_allow:
            raise ValueError(f"CIMD host not in allowlist: {host}")

    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if not ip_obj.is_global:
            raise ValueError(f"CIMD IP address is not globally routable: {host}")
        return

    try:
        addrinfos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"CIMD host resolution failed: {host}") from exc

    if not addrinfos:
        raise ValueError(f"CIMD host resolved to no addresses: {host}")

    for _, _, _, _, sockaddr in addrinfos:
        resolved_ip = ipaddress.ip_address(sockaddr[0])
        if not resolved_ip.is_global:
            raise ValueError(f"CIMD host resolved to non-public address: {resolved_ip}")


def validate_cimd_document(client_id: str, doc: Any) -> dict[str, Any]:
    """Validate a fetched CIMD JSON document and extract normalized client fields."""
    if not isinstance(doc, dict):
        raise ValueError("CIMD document must be a JSON object")
    if doc.get("client_id") != client_id:
        raise ValueError("CIMD document client_id mismatch")

    raw_redirects = doc.get("redirect_uris")
    if (
        not isinstance(raw_redirects, list)
        or not raw_redirects
        or len(raw_redirects) > 20
        or not all(isinstance(u, str) and is_valid_redirect_uri(u) for u in raw_redirects)
    ):
        raise ValueError("CIMD document contains invalid redirect_uris")

    methods_plural = doc.get("token_endpoint_auth_methods_supported")
    method_singular = doc.get("token_endpoint_auth_method")
    candidate_methods: set[str] = set()
    if isinstance(methods_plural, list):
        candidate_methods.update(str(m) for m in methods_plural if isinstance(m, str))
    if isinstance(method_singular, str) and method_singular:
        candidate_methods.add(method_singular)
    if not candidate_methods:
        candidate_methods.add("none")

    intersection = candidate_methods & SUPPORTED_CIMD_AUTH_METHODS
    if not intersection:
        raise ValueError("CIMD client does not support any compatible token endpoint auth method")

    parsed = urlparse(client_id)
    raw_name = doc.get("client_name")
    client_name = (
        raw_name.strip()[:128]
        if isinstance(raw_name, str) and raw_name.strip()
        else (parsed.hostname or client_id)[:128]
    )

    return {
        "client_id": client_id,
        "client_name": client_name,
        "redirect_uris": list(dict.fromkeys(raw_redirects)),
        "token_endpoint_auth_method": "none",
    }


async def fetch_cimd_metadata(
    client_id: str,
    *,
    allowed_hosts: list[str] | None = None,
    http_client: httpx.AsyncClient | None = None,
    skip_dns_check: bool = False,
) -> dict[str, Any]:
    """Fetch and validate a CIMD metadata document with SSRF protection and caching."""
    if not is_cimd_client_id(client_id):
        raise ValueError("Invalid CIMD client_id URL")

    now = time.monotonic()
    cached = _cimd_cache.get(client_id)
    if cached is not None and cached[0] > now:
        return cached[1]

    parsed = urlparse(client_id)
    if not skip_dns_check:
        _assert_safe_public_host(parsed.hostname or "", allowed_hosts=allowed_hosts)
    elif allowed_hosts:
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        normalized_allow = {h.strip().lower().rstrip(".") for h in allowed_hosts if h.strip()}
        if host not in normalized_allow:
            raise ValueError(f"CIMD host not in allowlist: {host}")

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=CIMD_FETCH_TIMEOUT_SECONDS,
        follow_redirects=False,
    )
    body_chunks: list[bytes] = []
    total_bytes = 0
    try:
        async with client.stream(
            "GET",
            client_id,
            headers={"Accept": "application/json"},
        ) as response:
            if response.status_code != 200:
                raise ValueError(f"CIMD endpoint returned HTTP {response.status_code}")

            content_type = (response.headers.get("content-type") or "").lower()
            if "json" not in content_type:
                raise ValueError("CIMD response is not JSON")

            raw_length = response.headers.get("content-length")
            if raw_length and raw_length.isdigit() and int(raw_length) > MAX_CIMD_BODY_BYTES:
                raise ValueError("CIMD document exceeds maximum allowed size")

            async for chunk in response.aiter_bytes(chunk_size=8192):
                total_bytes += len(chunk)
                if total_bytes > MAX_CIMD_BODY_BYTES:
                    raise ValueError("CIMD document exceeds maximum allowed size")
                body_chunks.append(chunk)
    except httpx.HTTPError as exc:
        raise ValueError(f"Failed to fetch CIMD document: {exc}") from exc
    finally:
        if owns_client:
            await client.aclose()

    try:
        raw_doc = json.loads(b"".join(body_chunks).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("CIMD response is not valid UTF-8 JSON") from exc

    normalized = validate_cimd_document(client_id, raw_doc)
    if len(_cimd_cache) >= MAX_CIMD_CACHE_ENTRIES:
        expired_keys = [k for k, (exp, _) in _cimd_cache.items() if exp <= now]
        for k in expired_keys:
            _cimd_cache.pop(k, None)
        while len(_cimd_cache) >= MAX_CIMD_CACHE_ENTRIES:
            _cimd_cache.pop(next(iter(_cimd_cache)))
    _cimd_cache[client_id] = (now + CIMD_CACHE_TTL_SECONDS, normalized)
    return normalized


async def resolve_or_sync_cimd_client(
    store: OAuthStore,
    client_id: str,
    *,
    allowed_scopes: str,
    allowed_hosts: list[str] | None = None,
    http_client: httpx.AsyncClient | None = None,
    skip_dns_check: bool = False,
) -> OAuthClient:
    """Resolve a CIMD client_id and upsert it into ``oauth_clients``.

    Respects admin revocation: if an existing row for ``client_id`` has been
    explicitly revoked or deactivated, resolution fails immediately without
    re-activating it.
    """
    existing = store.get_client_model(client_id)
    if existing is not None and (not existing.is_active or existing.revoked_at is not None):
        raise ValueError("CIMD client has been revoked")

    metadata = await fetch_cimd_metadata(
        client_id,
        allowed_hosts=allowed_hosts,
        http_client=http_client,
        skip_dns_check=skip_dns_check,
    )
    client, _ = store.create_or_update_client(
        client_id=metadata["client_id"],
        client_name=metadata["client_name"],
        redirect_uris=metadata["redirect_uris"],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method=metadata["token_endpoint_auth_method"],
        scope=allowed_scopes,
        client_secret=None,
        user_id=None,
    )
    return client
