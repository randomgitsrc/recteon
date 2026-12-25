"""HTTP client for remote Recteon server.

Provides RecteonClient class for CLI to operate in remote mode,
calling HTTP API instead of local SQLite database.
"""

from __future__ import annotations

from collections import namedtuple
from datetime import datetime
from typing import Any

import requests

from recteon.exceptions import NotFoundError, RecteonError
from recteon.timefmt import parse_iso

RemoteEntry = namedtuple(
    "RemoteEntry",
    [
        "id",
        "slug",
        "url",
        "summary",
        "status",
        "tags",
        "files",
        "expires_at",
        "created_at",
        "updated_at",
    ],
)

RemoteFile = namedtuple(
    "RemoteFile",
    ["id", "path", "filename", "language", "is_binary", "size", "line_count", "is_primary"],
    defaults=(False,),
)


class RecteonClient:
    """HTTP client for remote Recteon server.

    Mirrors EntryService interface, returns RemoteEntry/RemoteFile
    namedtuples for attribute-compatible access with SQLModel objects.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        token: str = "",
        timeout: int = 30,
        verify_ssl: bool = True,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.verify = verify_ssl
        self.headers: dict[str, str] = {}
        # JWT token takes priority over API Key
        if token:
            self.headers["Authorization"] = f"Bearer {token}"
        elif api_key:
            self.headers["X-API-Key"] = api_key
            # Backward compat: also send as Bearer for older servers
            self.headers["Authorization"] = f"Bearer {api_key}"

    def _parse_entry(self, data: dict[str, Any]) -> RemoteEntry:
        """Convert API JSON dict to RemoteEntry."""
        # Validate required fields
        slug = data.get("slug", "")
        if not slug:
            raise RecteonError("Invalid API response: missing 'slug' field")

        # Parse files
        files = [
            RemoteFile(
                id=f.get("id"),
                path=f.get("path"),
                filename=f.get("filename", ""),
                language=f.get("language"),
                is_binary=f.get("is_binary", False),
                size=f.get("size", 0),
                line_count=f.get("line_count"),
                is_primary=bool(f.get("is_primary", False)),
            )
            for f in data.get("files", [])
        ]

        # Parse datetime fields
        def _parse_dt(key: str) -> datetime | None:
            v = data.get(key)
            return parse_iso(v) if v else None

        # Build URL: prefer server-returned, fallback to client construction
        url = data.get("url") or f"{self.base_url}/{slug}"

        return RemoteEntry(
            id=data.get("id"),
            slug=slug,
            url=url,
            summary=data.get("summary", ""),
            status=data.get("status", "active"),
            tags=data.get("tags", []),
            files=files,
            expires_at=_parse_dt("expires_at"),
            created_at=_parse_dt("created_at"),
            updated_at=_parse_dt("updated_at"),
        )

    def _handle_error(self, resp: requests.Response) -> None:
        """Handle HTTP error responses with friendly messages."""
        status_map = {
            400: "Bad request",
            401: "Authentication failed: check remote.api_key",
            403: "Permission denied",
            404: "Entry not found",
            409: "Entry already exists",
            413: "File too large",
            422: "Validation failed",
            429: "Rate limited: please retry later",
        }

        if resp.status_code == 404:
            raise NotFoundError("Entry not found")

        message = status_map.get(resp.status_code, f"Server error ({resp.status_code})")

        # Try to get detailed error from response
        try:
            error_data = resp.json()
            if isinstance(error_data, dict) and "error" in error_data:
                detail = error_data["error"].get("message", "")
                if detail:
                    message = f"{message}: {detail}"
        except Exception:
            pass

        raise RecteonError(message)

    def create_entry(
        self,
        summary: str,
        slug: str | None = None,
        tags: list[str] | None = None,
        files_data: list[dict[str, Any]] | None = None,
        dirs_data: list[dict[str, str]] | None = None,
        expires_in: str | None = None,
        is_public: bool | None = None,
        team_id: str | None = None,
        team_ids: list[str] | None = None,
    ) -> RemoteEntry:
        """POST /api/v1/entries — Create a new entry."""
        payload: dict[str, Any] = {
            "summary": summary,
            "slug": slug,
            "tags": tags or [],
            **({"is_public": is_public} if is_public is not None else {}),
            "files": files_data or [],
            "dirs": dirs_data or [],
            "expires_in": expires_in,
        }
        if team_ids:
            payload["team_ids"] = list(team_ids)
            if is_public is not True:
                payload["is_public"] = False
        elif team_id is not None:
            payload["team_id"] = team_id
            payload["is_public"] = False

        resp = requests.post(
            f"{self.base_url}/api/v1/entries",
            json=payload,
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 201:
            self._handle_error(resp)

        return self._parse_entry(resp.json())

    def list_entries(
        self,
        q: str | None = None,
        tags: list[str] | None = None,
        status: str | None = None,
        page: int = 1,
        per_page: int = 20,
        team: str | None = None,
    ) -> dict[str, Any]:
        """GET /api/v1/entries — List entries with pagination.

        Returns dict with items, total, page, per_page.
        """
        params: dict[str, Any] = {
            "page": page,
            "per_page": per_page,
        }
        if q:
            params["q"] = q
        if tags:
            params["tags"] = ",".join(tags)
        if status:
            params["status"] = status
        if team is not None:
            params["team"] = team

        resp = requests.get(
            f"{self.base_url}/api/v1/entries",
            params=params,
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 200:
            self._handle_error(resp)

        return resp.json()

    def list_teams(self) -> dict[str, Any]:
        """GET /api/v1/teams — Owned + joined team partitions."""
        resp = requests.get(
            f"{self.base_url}/api/v1/teams",
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 200:
            self._handle_error(resp)

        return resp.json()

    def get_entry(self, slug: str) -> RemoteEntry:
        """GET /api/v1/entries/{slug} — Get entry details."""
        resp = requests.get(
            f"{self.base_url}/api/v1/entries/{slug}",
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 200:
            self._handle_error(resp)

        return self._parse_entry(resp.json())

    def delete_entry(self, slug: str) -> dict[str, bool]:
        """DELETE /api/v1/entries/{slug} — Delete an entry."""
        resp = requests.delete(
            f"{self.base_url}/api/v1/entries/{slug}",
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code not in (200, 204):
            self._handle_error(resp)

        return {"ok": True}

    def login(self, username: str, password: str) -> dict[str, Any]:
        """POST /api/v1/auth/login — Login and get JWT token."""
        resp = requests.post(
            f"{self.base_url}/api/v1/auth/login",
            json={"username": username, "password": password},
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 200:
            self._handle_error(resp)

        return resp.json()

    # --- API Key management (remote only) ---

    def create_api_key(self, name: str, expires_in: str | None = None) -> dict[str, Any]:
        """POST /api/v1/apikeys — Create a new API key."""
        payload: dict[str, Any] = {"name": name}
        if expires_in:
            payload["expires_in"] = expires_in

        resp = requests.post(
            f"{self.base_url}/api/v1/apikeys",
            json=payload,
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 201:
            self._handle_error(resp)

        return resp.json()

    def list_api_keys(self) -> dict[str, Any]:
        """GET /api/v1/apikeys — List API keys."""
        resp = requests.get(
            f"{self.base_url}/api/v1/apikeys",
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 200:
            self._handle_error(resp)

        return resp.json()

    def revoke_api_key(self, key_id: int) -> dict[str, Any]:
        """DELETE /api/v1/apikeys/{key_id} — Revoke an API key."""
        resp = requests.delete(
            f"{self.base_url}/api/v1/apikeys/{key_id}",
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 200:
            self._handle_error(resp)

        return resp.json()

    def cleanup_expired_keys(self) -> dict[str, Any]:
        """DELETE /api/v1/apikeys/expired — Cleanup expired API keys."""
        resp = requests.delete(
            f"{self.base_url}/api/v1/apikeys/expired",
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 200:
            self._handle_error(resp)

        return resp.json()

    def admin_stats(self) -> dict[str, Any]:
        """GET /api/v1/admin/stats — Get system statistics."""
        resp = requests.get(
            f"{self.base_url}/api/v1/admin/stats",
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 200:
            self._handle_error(resp)

        return resp.json()

    def admin_cleanup(self) -> dict[str, Any]:
        """POST /api/v1/admin/cleanup — Cleanup expired entries."""
        resp = requests.post(
            f"{self.base_url}/api/v1/admin/cleanup",
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 200:
            self._handle_error(resp)

        return resp.json()

    def list_users(
        self, username: str | None = None, page: int = 1, per_page: int = 20
    ) -> list[dict[str, Any]]:
        """GET /api/v1/admin/users — List users."""
        params: dict[str, Any] = {"page": page, "per_page": per_page}
        if username:
            params["username"] = username

        resp = requests.get(
            f"{self.base_url}/api/v1/admin/users",
            params=params,
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 200:
            self._handle_error(resp)

        return resp.json()

    def delete_user(self, user_id: int) -> None:
        """DELETE /api/v1/admin/users/{user_id} — Delete a user."""
        resp = requests.delete(
            f"{self.base_url}/api/v1/admin/users/{user_id}",
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code not in (200, 204):
            self._handle_error(resp)

    def reset_user_password(self, user_id: int, new_password: str) -> dict[str, Any]:
        """POST /api/v1/admin/users/{user_id}/reset-password — Reset user password."""
        resp = requests.post(
            f"{self.base_url}/api/v1/admin/users/{user_id}/reset-password",
            json={"new_password": new_password},
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code not in (200, 204):
            self._handle_error(resp)

        if resp.status_code == 204:
            return {}
        return resp.json()

    def change_password(self, old_password: str, new_password: str) -> None:
        """POST /api/v1/auth/change-password — Change own password."""
        resp = requests.post(
            f"{self.base_url}/api/v1/auth/change-password",
            json={"old_password": old_password, "new_password": new_password},
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code not in (200, 204):
            self._handle_error(resp)

    def delete_self(self, confirm_username: str | None = None) -> None:
        """DELETE /api/v1/auth/me — Delete own account."""
        params = {}
        if confirm_username:
            params["confirm_username"] = confirm_username

        resp = requests.delete(
            f"{self.base_url}/api/v1/auth/me",
            params=params,
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code == 409:
            data = resp.json()
            detail = data.get("detail", data)
            if isinstance(detail, dict) and detail.get("code") == "last_admin":
                raise RecteonError(
                    f"last_admin:{detail.get('message', 'Last admin - confirm required')}"
                )
            raise RecteonError(detail.get("message", "Conflict"))

        if resp.status_code not in (200, 204):
            self._handle_error(resp)

    def whoami(self) -> dict[str, Any]:
        """GET /api/v1/auth/me — Get current user info."""
        resp = requests.get(
            f"{self.base_url}/api/v1/auth/me",
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code != 200:
            self._handle_error(resp)

        return resp.json()

    def update_entry(self, slug: str, **kwargs: Any) -> dict[str, Any]:
        """PATCH /api/v1/entries/{slug} — Update an entry."""
        resp = requests.patch(
            f"{self.base_url}/api/v1/entries/{slug}",
            json=kwargs,
            headers=self.headers,
            timeout=self.timeout,
            verify=self.verify,
        )

        if resp.status_code not in (200, 204):
            self._handle_error(resp)

        if resp.status_code == 204:
            return {}
        return resp.json()
