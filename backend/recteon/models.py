"""SQLModel data models for Recteon.

Defines Entry and File models with proper relationships,
indexes, and FTS5 integration.
"""

import hmac
import re
import secrets
import string
from datetime import datetime, timezone
from enum import Enum
from typing import TYPE_CHECKING, Any

from pydantic import field_serializer, field_validator
from sqlalchemy import Column, DateTime, ForeignKey, Index, Text, UniqueConstraint, text
from sqlalchemy.dialects.sqlite import JSON
from sqlmodel import Field, Relationship, SQLModel

from recteon.timefmt import utc_iso_z

if TYPE_CHECKING:
    pass


# Valid slug characters: lowercase letters, digits, underscores, hyphens
SLUG_PATTERN = r"^[a-z0-9_-]+$"
VALID_SLUG_CHARS = set(string.ascii_lowercase + string.digits + "_-")

# G4 credential governance & audit constants
AGENT_KEY_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"
CREDENTIAL_VISIBILITY_VALUES = ("private", "team", "public")
CREDENTIAL_DELETE_POLICY_VALUES = ("any", "own_only", "disabled")
AUDIT_ACTION_VALUES = (
    "create",
    "update",
    "delete",
    "archive",
    "restore",
    "visibility_change",
    "permission_denied",
)


class EntryStatus(str, Enum):
    """Entry status enum."""

    ACTIVE = "active"
    ARCHIVED = "archived"
    PUBLISHED = "published"


def generate_slug(length: int = 6) -> str:
    """Generate a random slug.

    Uses URL-safe characters excluding _ and - for maximum compatibility.
    """
    # Use only alphanumeric for random part
    chars = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(chars) for _ in range(length))


def validate_slug(slug: str) -> tuple[bool, str]:
    """Validate a slug.

    Args:
        slug: The slug to validate

    Returns:
        (is_valid, error_message)
    """
    if not slug:
        return False, "Slug cannot be empty"

    if len(slug) > 64:
        return False, "Slug cannot exceed 64 characters"

    if not all(c in VALID_SLUG_CHARS for c in slug):
        return False, "Slug can only contain lowercase letters, digits, underscores, and hyphens"

    return True, ""


def now_utc() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(timezone.utc)


API_KEY_PREFIX = "rc_live_"
API_KEY_HMAC_KEY = b"recteon-api-key"


def hash_api_key(key: str) -> str:
    """HMAC-SHA256 hash of an API key."""
    return hmac.new(API_KEY_HMAC_KEY, key.encode(), "sha256").hexdigest()


class UtcSerializeMixin(SQLModel):
    """Serialize datetime fields as ISO 8601 UTC strings ending in ``Z``.

    Only applies to JSON mode, so ``model_dump()`` keeps returning real
    ``datetime`` values. Must never be inherited by a ``table=True`` model.
    """

    @field_serializer("*", when_used="json", check_fields=False)
    def _serialize_utc(self, value: object, _info: object) -> object:
        return utc_iso_z(value) if isinstance(value, datetime) else value


class EntryBase(SQLModel):
    """Base model for Entry."""

    summary: str = Field(..., min_length=1, max_length=500)
    status: EntryStatus = Field(
        default=EntryStatus.ACTIVE,
        sa_column_kwargs={"server_default": "active"},
    )
    tags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    user_id: str = Field(default="default", sa_column_kwargs={"server_default": "default"})
    is_public: bool = Field(default=True, sa_column_kwargs={"server_default": "1"})
    owner_id: int | None = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
    )
    team_id: int | None = Field(
        default=None,
        sa_column=Column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True),
    )
    expires_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    archived_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    archive_delete_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
        description="Absolute deadline for permanent deletion of archived entries (paused while starred)",
    )


class UserBase(SQLModel):
    """Base model for User."""

    username: str = Field(..., min_length=3, max_length=32, unique=True, index=True)
    password_hash: str = Field(..., max_length=128)
    display_name: str | None = Field(default=None, max_length=64)
    is_active: bool = Field(default=True, sa_column_kwargs={"server_default": "1"})
    is_admin: bool = Field(default=False, sa_column_kwargs={"server_default": "0"})
    disabled_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    disabled_by: int | None = Field(default=None, foreign_key="users.id")
    disabled_reason: str | None = Field(default=None, max_length=500)


class User(UserBase, table=True):
    """User model - represents a registered user.

    Attributes:
        id: Primary key
        username: Login name (3-32 chars, alphanumeric + underscore + hyphen)
        password_hash: bcrypt hash (rounds=12)
        display_name: Optional display name (falls back to username)
        is_active: Whether the user is enabled (disabled users cannot login)
        created_at: Creation timestamp
        updated_at: Last update timestamp
    """

    __tablename__ = "users"
    __table_args__ = {"sqlite_autoincrement": True}

    id: int | None = Field(default=None, primary_key=True)
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    updated_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
            onupdate=text("CURRENT_TIMESTAMP"),
        ),
    )

    # Relationships
    entries: list["Entry"] = Relationship(back_populates="owner")
    api_keys: list["ApiKey"] = Relationship(back_populates="user")

    def __repr__(self) -> str:
        return f"<User(id={self.id}, username={self.username!r})>"


class Team(SQLModel, table=True):
    """Team model — a named group of users that can share private entries.

    owner_id CASCADE: deleting the owner user removes their teams (BDD-20).
    """

    __tablename__ = "teams"
    __table_args__ = (
        Index("idx_teams_slug", "slug", unique=True),
        Index("idx_teams_owner_id", "owner_id"),
        Index("ux_teams_owner_name", "owner_id", "name", unique=True),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(..., min_length=1, max_length=64)
    slug: str = Field(..., max_length=64)
    owner_id: int = Field(
        ...,
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    )
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    updated_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
            onupdate=text("CURRENT_TIMESTAMP"),
        ),
    )

    def __repr__(self) -> str:
        return f"<Team(id={self.id}, slug={self.slug!r})>"


class TeamMember(SQLModel, table=True):
    """Team membership — composite PK (team_id, user_id).

    Both FKs CASCADE so deleting a team or a user removes memberships.
    """

    __tablename__ = "team_members"
    __table_args__ = (
        Index("idx_team_members_user_id", "user_id"),
        Index("idx_team_members_team_id", "team_id"),
    )

    team_id: int = Field(
        ...,
        foreign_key="teams.id",
        ondelete="CASCADE",
        primary_key=True,
    )
    user_id: int = Field(
        ...,
        foreign_key="users.id",
        ondelete="CASCADE",
        primary_key=True,
    )
    joined_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )

    def __repr__(self) -> str:
        return f"<TeamMember(team_id={self.team_id}, user_id={self.user_id})>"


class EntryTeamShare(SQLModel, table=True):
    """Many-to-many read-only team visibility join table for entries (G8).

    Composite PK (entry_id, team_id). Both FKs CASCADE so deleting an entry or
    a team removes only the share link without harming the other side.
    """

    __tablename__ = "entry_team_shares"
    __table_args__ = (
        Index("idx_entry_team_shares_entry_id", "entry_id"),
        Index("idx_entry_team_shares_team_id", "team_id"),
    )

    entry_id: int = Field(
        ...,
        foreign_key="entries.id",
        ondelete="CASCADE",
        primary_key=True,
    )
    team_id: int = Field(
        ...,
        foreign_key="teams.id",
        ondelete="CASCADE",
        primary_key=True,
    )
    shared_by: int | None = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )

    def __repr__(self) -> str:
        return f"<EntryTeamShare(entry_id={self.entry_id}, team_id={self.team_id})>"


class ApiKey(SQLModel, table=True):
    """API Key model — bound to user, permissions equivalent to JWT."""

    __tablename__ = "api_keys"
    __table_args__ = (
        Index("idx_api_keys_user_name", "user_id", "name", unique=True),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(..., foreign_key="users.id", index=True)
    name: str = Field(..., min_length=1, max_length=64)
    key_prefix: str = Field(..., max_length=16)
    key_hash: str = Field(..., max_length=64, unique=True)
    scopes: str | None = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    display_label: str | None = Field(default=None, max_length=128)
    agent_key: str | None = Field(default=None, max_length=64)
    client_type: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    default_team_id: int | None = Field(default=None)
    default_visibility: str | None = Field(default=None, max_length=16)
    delete_policy: str = Field(
        default="any",
        max_length=16,
        sa_column_kwargs={"nullable": False, "server_default": "'any'"},
    )
    expires_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    last_used_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    last_tool_name: str | None = Field(default=None, max_length=128)
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    updated_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
            onupdate=text("CURRENT_TIMESTAMP"),
        ),
    )

    # Relationships
    user: User = Relationship(back_populates="api_keys")

    def __repr__(self) -> str:
        return f"<ApiKey(id={self.id}, name={self.name!r}, prefix={self.key_prefix!r})>"


class Entry(EntryBase, table=True):
    """Entry model - represents a document/code showcase.

    Attributes:
        id: Internal primary key (auto-incrementing integer)
        slug: URL-friendly unique identifier
        summary: Human-readable description
        status: active, archived, or published
        tags: List of string tags (stored as JSON)
        user_id: For future multi-user support (currently "default")
        expires_at: Optional expiration datetime
        created_at: Creation timestamp
        updated_at: Last update timestamp
    """

    __tablename__ = "entries"
    __table_args__ = {"sqlite_autoincrement": True}

    id: int | None = Field(default=None, primary_key=True)
    slug: str = Field(..., index=True, unique=True)

    idempotency_key: str | None = Field(
        default=None,
        max_length=128,
        sa_column_kwargs={"nullable": True, "default": None},
    )
    idempotency_fingerprint: str | None = Field(
        default=None,
        max_length=64,
        sa_column_kwargs={"nullable": True, "default": None},
    )

    # G16 revision & collaboration metadata
    entry_uid: str = Field(
        default_factory=lambda: secrets.token_hex(8),
        max_length=16,
        unique=True,
        index=True,
    )
    head_version: int = Field(
        default=0,
        sa_column_kwargs={"nullable": False, "server_default": "0"},
    )
    audience_generation: int = Field(
        default=1,
        sa_column_kwargs={"nullable": False, "server_default": "1"},
    )
    team_history_start_version: int = Field(
        default=1,
        sa_column_kwargs={"nullable": False, "server_default": "1"},
    )

    # G4 unforgeable server-side origin provenance & isolated declared context
    created_by_auth_type: str | None = Field(default=None, max_length=32)
    created_by_credential_id: int | None = Field(default=None)
    created_by_snapshot: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    updated_by_auth_type: str | None = Field(default=None, max_length=32)
    updated_by_credential_id: int | None = Field(default=None)
    updated_by_snapshot: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    declared_context: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )

    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    updated_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
            onupdate=text("CURRENT_TIMESTAMP"),
        ),
    )

    # Relationships
    files: list["File"] = Relationship(
        back_populates="entry",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    shares: list["EntryShare"] = Relationship(
        back_populates="entry",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    owner: User | None = Relationship(back_populates="entries")

    def __repr__(self) -> str:
        return f"<Entry(id={self.id}, slug={self.slug!r})>"


class EntryShare(SQLModel, table=True):
    """Share link model — grants temporary read access to private entries."""

    __tablename__ = "entry_shares"
    __table_args__ = (Index("idx_entry_shares_entry_prefix", "entry_id", "token_prefix"),)

    id: int | None = Field(default=None, primary_key=True)
    entry_id: int = Field(foreign_key="entries.id", index=True)
    token_hash: str = Field(unique=True, max_length=64, index=True)
    token_prefix: str = Field(max_length=8)
    expires_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    max_views: int | None = Field(default=None, ge=1)
    view_count: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    created_by: int = Field(foreign_key="users.id", index=True)
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    revoked_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    pinned_version: int | None = Field(
        default=None,
        sa_column_kwargs={"nullable": True},
    )

    entry: Entry | None = Relationship(back_populates="shares")
    creator: User | None = Relationship()

    def __repr__(self) -> str:
        return f"<EntryShare(id={self.id}, prefix={self.token_prefix!r})>"


class EntryRead(SQLModel, table=True):
    __tablename__ = "entry_reads"
    __table_args__ = (
        Index("idx_entry_reads_entry_id", "entry_id"),
        Index("idx_entry_reads_entry_channel", "entry_id", "channel"),
        Index("idx_entry_reads_reader", "reader_id"),
        Index("idx_entry_reads_read_at", "read_at"),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    entry_id: int | None = Field(default=None, index=True)
    action: str = Field(default="read", max_length=20)
    channel: str = Field(default="api", max_length=20)
    source: str | None = Field(default=None, max_length=20)
    reader_type: str = Field(default="anonymous", max_length=20)
    reader_id: int | None = Field(default=None)
    is_self_read: bool = Field(default=False)
    count: int = Field(default=1)
    window_key: str = Field(unique=True, max_length=200)
    reader_fingerprint: str = Field(default="", max_length=50)
    read_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(DateTime(timezone=False), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(DateTime(timezone=False), nullable=False),
    )


class EntryStar(SQLModel, table=True):
    """Star model — a user bookmark on an entry.

    entry_id is a plain integer (NO FK) so stars survive entry deletion (D3).
    user_id FK CASCADE — deleting the user removes their stars automatically.
    tombstone_id is a plain integer (NO FK) binding this star to a tombstone
    when the entry is deleted while starred.
    The partial unique index (entry_id, user_id) WHERE tombstone_id IS NULL
    prevents duplicate live stars while allowing tombstone-bound rows to coexist.
    """

    __tablename__ = "entry_stars"
    __table_args__ = (
        Index("idx_entry_stars_entry_id", "entry_id"),
        Index("idx_entry_stars_user_id", "user_id"),
        Index("idx_entry_stars_tombstone_id", "tombstone_id"),
    )

    id: int | None = Field(default=None, primary_key=True)
    entry_id: int = Field(..., description="Plain integer, no FK (survives entry deletion)")
    user_id: int = Field(
        ...,
        foreign_key="users.id",
        ondelete="CASCADE",
        index=True,
    )
    tombstone_id: int | None = Field(default=None)
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )

    def __repr__(self) -> str:
        return f"<EntryStar(id={self.id}, entry_id={self.entry_id}, user_id={self.user_id})>"


class EntryTombstone(SQLModel, table=True):
    """Tombstone model — lightweight placeholder after an entry is permanently deleted.

    Snapshots the entry slug/title so starred users see what was removed.
    deleted_by is a username TEXT snapshot (no FK) — stays readable after the
    deleting user is gone.
    """

    __tablename__ = "entry_tombstones"

    id: int | None = Field(default=None, primary_key=True)
    entry_id: int | None = Field(default=None, description="Snapshot reference, not used for lookup")
    slug: str = Field(..., max_length=64)
    title: str = Field(..., max_length=500)
    cover: str | None = Field(default=None, max_length=500)
    deleted_by: str = Field(..., max_length=32)
    deleted_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    reason: str = Field(default="author_deleted", max_length=32)

    def __repr__(self) -> str:
        return f"<EntryTombstone(id={self.id}, slug={self.slug!r}, reason={self.reason!r})>"


class EntryAuditEvent(SQLModel, table=True):
    """Independent audit event log for entry lifecycle and governance checks.

    No SQL foreign keys to entries/users/credentials so audit history survives
    entry deletion and credential revocation.
    """

    __tablename__ = "entry_audit_events"
    __table_args__ = (
        Index("idx_entry_audit_events_entry_id", "entry_id"),
        Index("idx_entry_audit_events_entry_slug", "entry_slug"),
        Index("idx_entry_audit_events_owner_user_id", "owner_user_id"),
        Index("idx_entry_audit_events_actor_user_id", "actor_user_id"),
        Index(
            "idx_entry_audit_events_actor_credential",
            "actor_auth_type",
            "actor_credential_id",
        ),
        Index("idx_entry_audit_events_created_at", "created_at"),
    )

    id: int | None = Field(default=None, primary_key=True)
    entry_id: int | None = Field(default=None)
    entry_slug: str | None = Field(default=None, max_length=128)
    team_id: int | None = Field(default=None)
    owner_user_id: int | None = Field(default=None)
    action: str = Field(..., max_length=32)
    actor_user_id: int | None = Field(default=None)
    actor_auth_type: str | None = Field(default=None, max_length=32)
    actor_credential_id: int | None = Field(default=None)
    actor_snapshot: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    mcp_tool_name: str | None = Field(default=None, max_length=128)
    request_id: str | None = Field(default=None, max_length=128)
    declared_session_ref: str | None = Field(default=None, max_length=256)
    diff_summary: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<EntryAuditEvent(id={self.id}, action={self.action!r}, "
            f"entry_slug={self.entry_slug!r})>"
        )


class EntryReadStats(SQLModel, table=True):
    __tablename__ = "entry_read_stats"

    entry_id: int = Field(primary_key=True)
    total_reads: int = Field(default=0)
    unique_readers: int = Field(default=0)
    by_action: str = Field(default="{}", sa_column=Column(Text))
    by_channel: str = Field(default="{}", sa_column=Column(Text))
    by_source: str = Field(default="{}", sa_column=Column(Text))
    reader_fingerprints: str = Field(default="")
    last_read_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    updated_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(DateTime(timezone=False), nullable=False),
    )


class ReadStatsResponse(UtcSerializeMixin):
    total_count: int = 0
    unique_readers: int = 0
    by_channel: dict[str, int] = {}
    by_action: dict[str, int] = {}
    by_source: dict[str, int] = {}
    last_read_at: datetime | None = None


class ReadEventResponse(UtcSerializeMixin):
    id: int
    action: str
    channel: str
    reader_type: str
    reader_id: int | None
    is_self_read: bool
    count: int
    read_at: datetime
    updated_at: datetime


class ReadEventListResponse(SQLModel):
    items: list[ReadEventResponse]
    total: int
    page: int
    per_page: int


class FileBase(SQLModel):
    """Base model for File."""

    path: str | None = Field(default=None, max_length=500)
    filename: str = Field(..., min_length=1, max_length=255)
    language: str | None = Field(default=None, max_length=50)
    is_binary: bool = Field(default=False)
    is_primary: bool = Field(default=False, sa_column_kwargs={"server_default": "0"})
    size: int = Field(..., ge=0)
    sha256: str | None = Field(default=None, max_length=64)
    line_count: int | None = Field(default=None, ge=0)


class File(FileBase, table=True):
    """File model - represents a file within an entry.

    Attributes:
        id: Internal primary key
        entry_id: Foreign key to parent entry
        path: Relative path within entry (e.g., "src/main.py")
        filename: Just the filename (e.g., "main.py")
        language: Detected language (e.g., "python")
        is_binary: Whether file is binary (not text)
        size: File size in bytes
        sha256: SHA256 hash of content (for integrity)
        created_at: Creation timestamp
    """

    __tablename__ = "files"

    id: int | None = Field(default=None, primary_key=True)
    entry_id: int = Field(..., foreign_key="entries.id", index=True)
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )

    # Relationships
    entry: Entry = Relationship(back_populates="files")

    def __repr__(self) -> str:
        return f"<File(id={self.id}, path={self.path!r})>"


class OAuthClient(SQLModel, table=True):
    """OAuth 2.1 registered client (no SQL FK to users, D1/BDD-28)."""

    __tablename__ = "oauth_clients"

    id: int | None = Field(default=None, primary_key=True)
    client_id: str = Field(..., max_length=512, unique=True, index=True)
    client_name: str = Field(..., max_length=200)
    client_secret_hash: str | None = Field(default=None, max_length=128)
    redirect_uris: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False),
    )
    grant_types: list[str] = Field(
        default_factory=lambda: ["authorization_code", "refresh_token"],
        sa_column=Column(JSON, nullable=False),
    )
    response_types: list[str] = Field(
        default_factory=lambda: ["code"],
        sa_column=Column(JSON, nullable=False),
    )
    token_endpoint_auth_method: str = Field(default="none", max_length=64)
    scope: str = Field(default="read write", max_length=500)
    user_id: int | None = Field(default=None, index=True)
    is_active: bool = Field(default=True, sa_column_kwargs={"server_default": "1"})
    revoked_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    updated_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
            onupdate=text("CURRENT_TIMESTAMP"),
        ),
    )

    def __repr__(self) -> str:
        return f"<OAuthClient(id={self.id}, client_id={self.client_id!r})>"


class OAuthGrant(SQLModel, table=True):
    """OAuth 2.1 user consent grant (no SQL FK to users/clients, D1/BDD-28)."""

    __tablename__ = "oauth_grants"
    __table_args__ = (
        Index("idx_oauth_grants_user_client", "user_id", "client_id"),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, index=True)
    client_id: str = Field(..., max_length=512, index=True)
    scopes: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    display_label: str | None = Field(default=None, max_length=128)
    agent_key: str | None = Field(default=None, max_length=64)
    client_type: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    default_team_id: int | None = Field(default=None)
    default_visibility: str | None = Field(default=None, max_length=16)
    delete_policy: str = Field(
        default="any",
        max_length=16,
        sa_column_kwargs={"nullable": False, "server_default": "'any'"},
    )
    last_used_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    last_tool_name: str | None = Field(default=None, max_length=128)
    expires_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    revoked_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    updated_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
            onupdate=text("CURRENT_TIMESTAMP"),
        ),
    )

    def __repr__(self) -> str:
        return f"<OAuthGrant(id={self.id}, user_id={self.user_id}, client_id={self.client_id!r})>"


class OAuthToken(SQLModel, table=True):
    """OAuth 2.1 issued access/refresh token record (no SQL FK, D1/BDD-28)."""

    __tablename__ = "oauth_tokens"

    id: int | None = Field(default=None, primary_key=True)
    grant_id: int | None = Field(default=None, index=True)
    user_id: int | None = Field(default=None, index=True)
    client_id: str | None = Field(default=None, max_length=512, index=True)
    token_hash: str = Field(..., max_length=64, unique=True, index=True)
    token_type: str = Field(default="access", max_length=32)
    scope: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    resource: str | None = Field(default=None, max_length=2000)
    parent_token_id: int | None = Field(default=None, index=True)
    expires_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    revoked_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )

    def __repr__(self) -> str:
        return f"<OAuthToken(id={self.id}, grant_id={self.grant_id}, type={self.token_type!r})>"


class OAuthConsentPending(SQLModel, table=True):
    """Pending OAuth consent & single-use authorization code state (no SQL FK, D1/BDD-28)."""

    __tablename__ = "oauth_consent_pending"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, index=True)
    client_id: str = Field(..., max_length=512, index=True)
    redirect_uri: str = Field(..., max_length=2000)
    scope: str = Field(default="", max_length=500)
    resource: str | None = Field(default=None, max_length=2000)
    state: str | None = Field(default=None, max_length=500)
    code_challenge: str | None = Field(default=None, max_length=256)
    code_challenge_method: str | None = Field(default=None, max_length=16)
    csrf_token_hash: str = Field(..., max_length=64, unique=True, index=True)
    status: str = Field(default="pending", max_length=32)
    auth_code_hash: str | None = Field(default=None, max_length=64, index=True)
    grant_id: int | None = Field(default=None, index=True)
    code_used_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    expires_at: datetime = Field(
        ...,
        sa_column=Column(DateTime(timezone=False), nullable=False),
    )
    consumed_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )

    def __repr__(self) -> str:
        return f"<OAuthConsentPending(id={self.id}, client_id={self.client_id!r}, status={self.status!r})>"


# Additional indexes
Index("idx_entries_status", Entry.status)
Index("idx_entries_user_id", Entry.user_id)
Index("idx_entries_is_public", Entry.is_public)
Index(
    "idx_entries_is_public_status_created", Entry.is_public, Entry.status, Entry.created_at.desc()
)
Index("idx_entries_expires_at", Entry.expires_at)
Index("idx_entries_created_at", Entry.created_at)
Index("idx_entries_updated_at", Entry.updated_at)
Index("idx_entries_team_id", Entry.team_id)


# FTS5 setup for full-text search
class EntryFTS(SQLModel):
    """FTS5 virtual table for full-text search.

    Mirrors summary and tags from Entry for efficient search.
    Note: The actual FTS5 table is created via raw SQL in database.py
    """

    # This is not a real table - FTS5 table is created manually in database.py
    # We define this as a non-table model to avoid SQLModel issues
    pass


# Pydantic schemas for API


class EntryCreate(SQLModel):
    """Schema for creating a new entry.

    All fields are optional except summary (validated in service).
    """

    summary: str = Field(..., min_length=1, max_length=500)
    slug: str | None = Field(default=None, max_length=64)
    tags: list[str] = Field(default_factory=list)
    expires_in: str | None = Field(
        default=None,
        description="Duration like '7d', '1h', '30m'. Default: server-configured (see /api/v1/config/limits). Use '0' for no expiration.",
    )
    team_id: str | None = Field(
        default=None,
        max_length=64,
        description="Team slug to publish to (team-visible). Overrides is_public to false.",
    )
    team_ids: list[str] | None = Field(
        default=None,
        description="List of team slugs to share this entry with (read-only team visibility). Mutually exclusive with is_public=true.",
    )


class FileCreate(SQLModel):
    """Schema for creating a file within an entry."""

    path: str | None = Field(default=None, max_length=500)
    filename: str | None = Field(default=None, max_length=255)
    content: str | None = Field(default=None, description="File content as string")
    content_base64: str | None = Field(
        default=None,
        description="File content as base64-encoded string (for binary files)",
    )
    local_path: str | None = Field(
        default=None,
        description="Server-side path to read from (requires allowlist)",
    )
    is_primary: bool = Field(
        default=False,
        description="Mark this file as the primary default file for the entry",
    )


class DirCreate(SQLModel):
    """Schema for creating files from a directory."""

    path: str = Field(..., description="Server-side directory path to scan")


class EntryUpdate(SQLModel):
    """Schema for updating an entry."""

    summary: str | None = Field(default=None, min_length=1, max_length=500)
    status: EntryStatus | None = Field(default=None)
    tags: list[str] | None = Field(default=None)
    is_public: bool | None = Field(default=None)
    team_id: str | None = Field(
        default=None,
        max_length=64,
        description="Team slug to migrate to (None = remove team, private/public).",
    )
    team_ids: list[str] | None = Field(
        default=None,
        description="Replace shared team slugs ([] clears all teams). Mutually exclusive with is_public=true.",
    )
    expires_in: str | None = Field(
        default=None,
        description="Duration like '7d', '1h', '0' for never. Reactivates archived entries.",
    )
    add_files: list[FileCreate] | None = Field(default=None)
    remove_file_ids: list[int] | None = Field(default=None)
    add_dirs: list[DirCreate] | None = Field(default=None)


class FileInfo(SQLModel):
    """Schema for file metadata in API responses."""

    id: int
    path: str | None
    filename: str
    language: str | None
    is_binary: bool
    is_primary: bool = Field(default=False)
    size: int
    line_count: int | None = Field(
        default=None,
        description="Number of lines (for text files)",
    )
    sha256: str | None = Field(
        default=None,
        description="SHA-256 hex digest of original file bytes",
    )


class FileResponse(SQLModel):
    """Schema for file in entry response."""

    id: int
    path: str | None
    filename: str
    language: str | None
    is_binary: bool
    is_primary: bool = Field(default=False)
    size: int
    line_count: int | None = Field(
        default=None,
        description="Number of lines (for text files)",
    )
    sha256: str | None = Field(
        default=None,
        description="SHA-256 hex digest of original file bytes",
    )


class EntryShareContext(SQLModel):
    is_share_access: bool = False
    shared_by: str | None = None


class CountdownInfo(UtcSerializeMixin):
    """Archive-deletion countdown info for archived entries."""

    status: str = "running"  # paused | running | expired
    remaining_days: float = 0.0
    archive_delete_at: datetime | None = None


class StarResponse(UtcSerializeMixin):
    """Response for POST/DELETE /{slug}/star."""

    star_count: int = 0
    is_starred: bool = False
    already_starred: bool = False
    created: bool = False
    created_at: datetime | None = None


class TombstoneResponse(UtcSerializeMixin):
    """Tombstone card for star list / manage page."""

    id: int
    entry_id: int | None = None
    slug: str
    title: str
    cover: str | None = None
    deleted_by: str
    deleted_at: datetime
    reason: str = "author_deleted"


class TeamRef(SQLModel):
    """Team identity embedded in entry responses ({slug, name})."""

    slug: str
    name: str


class StarItem(UtcSerializeMixin):
    """Single item in GET /api/v1/stars (live entry or tombstone card)."""

    type: str  # "entry" | "tombstone"
    entry_id: int
    slug: str | None = None
    summary: str | None = None
    status: str | None = None
    is_public: bool | None = None
    owner_id: int | None = None
    username: str | None = None
    team_id: int | None = None
    team: TeamRef | None = None
    teams: list[TeamRef] = Field(default_factory=list)
    starred_at: datetime | None = None
    star_count: int = 0
    is_starred: bool = False
    expires_at: datetime | None = None
    archived_at: datetime | None = None
    countdown: CountdownInfo | None = None
    tombstone: TombstoneResponse | None = None


class StarListResponse(SQLModel):
    """Paginated list of current user's stars."""

    items: list[StarItem]
    total: int
    page: int
    per_page: int


class StarBatchRemoveRequest(SQLModel):
    """Body for DELETE /api/v1/stars (batch unstar)."""

    entry_ids: list[int] = Field(..., min_length=1, max_length=500)


class EntryResponse(UtcSerializeMixin):
    """Schema for entry response (single entry)."""

    id: int
    slug: str
    summary: str
    status: str
    tags: list[str]
    files: list[FileResponse]
    is_public: bool
    owner_id: int | None
    username: str | None
    team_id: int | None = None
    team: TeamRef | None = None
    teams: list[TeamRef] = Field(default_factory=list)
    expires_at: datetime | None
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    share_context: EntryShareContext | None = None
    revoked_shares: int | None = None
    read_stats: ReadStatsResponse | None = None
    star_count: int = 0
    is_starred: bool = False
    countdown: CountdownInfo | None = None
    added_file_count: int | None = None
    added_files: list[str] | None = None
    entry_uid: str | None = None
    head_version: int = 0
    resolved_version: int | None = None
    is_historical: bool = False
    audience_generation: int = 1
    team_history_start_version: int = 1
    pinned_url: str | None = None


class EntryListItem(UtcSerializeMixin):
    """Schema for entry in list response."""

    id: int
    slug: str
    summary: str
    tags: list[str]
    status: str
    file_count: int
    is_public: bool
    owner_id: int | None
    username: str | None
    team_id: int | None = None
    team: TeamRef | None = None
    teams: list[TeamRef] = Field(default_factory=list)
    expires_at: datetime | None
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    star_count: int = 0
    is_starred: bool = False
    countdown: CountdownInfo | None = None


class RawFileItem(SQLModel):
    """Single file raw content for /raw endpoint."""

    id: int
    filename: str
    path: str | None = None
    language: str | None = None
    is_binary: bool
    is_primary: bool = False
    size: int
    line_count: int | None = None
    content: str | None = None
    content_encoding: str | None = None
    file_url: str | None = None
    sha256: str | None = None


class EntryRawResponse(UtcSerializeMixin):
    """Response for GET /api/v1/entries/{slug}/raw."""

    slug: str
    summary: str
    tags: list[str]
    created_at: datetime
    is_public: bool | None = None
    primary_file: str | None = None
    origin: dict[str, Any] | None = None
    file_count: int | None = None
    total_size_bytes: int | None = None
    files: list[RawFileItem]
    raw_url: str
    team: TeamRef | None = None
    teams: list[TeamRef] = Field(default_factory=list)
    entry_uid: str | None = None
    head_version: int = 0
    resolved_version: int | None = None
    is_historical: bool = False
    audience_generation: int = 1
    pinned_url: str | None = None


class EntryListResponse(SQLModel):
    """Schema for paginated entry list."""

    items: list[EntryListItem]
    total: int
    page: int
    per_page: int
    owner_found: bool | None = Field(
        default=None,
        description="Tri-state: None=owner not specified or 'me' (N/A), "
        "True=username exists in database, "
        "False=username not found",
    )


class CopyFilesFromSpec(SQLModel):
    """Specification for server-side zero-copy file reuse from an existing entry (G15-T103)."""

    source_slug: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Slug of the source entry to copy files from server-side.",
    )
    files: list[str] | None = Field(
        default=None,
        description=(
            "Optional list of relative paths or unambiguous basenames to copy. "
            "When omitted, copies all files from the source entry (on create, "
            "paths colliding with newly provided files are skipped so new files override old ones)."
        ),
    )


class AppendFilesRequest(SQLModel):
    """JSON request schema for POST /api/v1/entries/{slug}/files (G15-T103)."""

    files: list[FileCreate] | None = Field(
        default=None,
        description="Inline UTF-8/base64 files to append (append-only).",
    )
    copy_files_from: CopyFilesFromSpec | None = Field(
        default=None,
        description="Optional server-side zero-copy file reuse specification.",
    )


class CreateEntryRequest(SQLModel):
    """Complete request schema for POST /entries."""

    summary: str = Field(..., min_length=1, max_length=500)
    slug: str | None = Field(default=None, max_length=64)
    tags: list[str] = Field(default_factory=list)
    is_public: bool = Field(default=True)
    team_id: str | None = Field(
        default=None,
        max_length=64,
        description="Team slug to publish to (team-visible). Forces is_public=false.",
    )
    team_ids: list[str] | None = Field(
        default=None,
        description="List of team slugs to share this entry with (read-only team visibility). Mutually exclusive with is_public=true.",
    )
    expires_in: str | None = Field(
        default=None,
        description="Duration like '7d', '1h', '30m'. Default: server-configured (see /api/v1/config/limits). Use '0' for no expiration.",
    )
    files: list[FileCreate] = Field(default_factory=list)
    dirs: list[DirCreate] = Field(default_factory=list)
    copy_files_from: CopyFilesFromSpec | None = Field(
        default=None,
        description="Optional server-side zero-copy source entry specification to copy files from.",
    )
    primary_path: str | None = Field(
        default=None,
        max_length=500,
        description="Relative path or filename of the primary file to display by default",
    )
    idempotency_key: str | None = Field(
        default=None,
        max_length=128,
        description="Idempotency key for safe retries. Same key + same owner returns existing entry (200). Cross-owner key returns 409.",
    )
    request_upload_session: bool = Field(
        default=False,
        description="When true, allows creating an entry with empty files and immediately issues a short-lived upload session.",
    )
    upload_session_ttl_seconds: int | None = Field(
        default=None,
        ge=60,
        le=1800,
        description="Optional upload session TTL in seconds (60-1800, default 600) when request_upload_session=true.",
    )
    upload_session_max_requests: int | None = Field(
        default=None,
        ge=1,
        le=30,
        description="Optional upload session max requests (1-30, default 10) when request_upload_session=true.",
    )

    @field_validator("idempotency_key")
    @classmethod
    def validate_idempotency_key(cls, v: str | None) -> str | None:
        if v is not None and v.strip() == "":
            raise ValueError("idempotency_key must not be empty")
        return v


class CreateEntryResponse(UtcSerializeMixin):
    """Response schema for POST /entries."""

    id: int
    slug: str
    url: str
    is_public: bool
    owner_id: int | None
    expires_at: datetime | None
    created_at: datetime
    files: list[FileResponse]
    team_id: int | None = None
    team: TeamRef | None = None
    teams: list[TeamRef] = Field(default_factory=list)
    origin: dict[str, Any] | None = None
    upload_session: "UploadSessionCreatedResponse | None" = None
    upload_session_error: str | None = None


# Team schemas


class TeamCreateRequest(SQLModel):
    """Body for POST /api/v1/teams."""

    name: str = Field(..., min_length=1, max_length=64)


class TeamRenameRequest(SQLModel):
    """Body for PATCH /api/v1/teams/{slug}."""

    name: str = Field(..., min_length=1, max_length=64)


class MemberAddRequest(SQLModel):
    """Body for POST /api/v1/teams/{slug}/members."""

    username: str = Field(..., min_length=1, max_length=64)


class TeamSummary(SQLModel):
    """Team in owned/joined partition lists."""

    slug: str
    name: str
    member_count: int = 0


class TeamMemberInfo(SQLModel):
    """A team member in detail responses."""

    id: int
    username: str


class TeamDetail(SQLModel):
    """Full team response (detail view)."""

    slug: str
    name: str
    member_count: int = 0
    owner_username: str | None = None
    members: list[TeamMemberInfo] = Field(default_factory=list)


class TeamsListResponse(SQLModel):
    """GET /api/v1/teams — owned + joined partitions."""

    owned: list[TeamSummary] = Field(default_factory=list)
    joined: list[TeamSummary] = Field(default_factory=list)


# Auth schemas


RESERVED_USERNAMES = {
    # authority / staff impersonation
    "admin", "administrator", "root", "superuser", "sysadmin", "moderator",
    "mod", "staff", "support", "help", "helpdesk", "official", "team",
    "security", "abuse", "webmaster", "postmaster", "hostmaster",
    # system / lifecycle placeholders
    "system", "default", "user", "guest", "anonymous", "null", "none",
    "undefined", "deleted", "unknown", "me",
    # product / infra
    "recteon", "api", "www", "mail", "email", "bot", "automation",
    "notifications", "noreply", "no-reply",
}


class UserRegister(SQLModel):
    """Schema for user registration."""

    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=8, max_length=72)
    display_name: str | None = Field(default=None, max_length=64)
    captcha_token: str | None = Field(
        default=None, description="Cap captcha token (required when captcha enabled)"
    )

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        if v.lower() in RESERVED_USERNAMES:
            raise ValueError(f"Username '{v}' is reserved")
        if not re.match(r"^[a-zA-Z0-9_-]+$", v):
            raise ValueError("Username must contain only letters, digits, underscores, and hyphens")
        return v


class UserLogin(SQLModel):
    """Schema for user login."""

    username: str
    password: str
    captcha_token: str | None = Field(
        default=None, description="Cap captcha token (required when captcha enabled)"
    )


class UserResponse(UtcSerializeMixin):
    """Schema for user in API responses."""

    id: int
    username: str
    display_name: str | None
    is_active: bool
    is_admin: bool
    created_at: datetime
    disabled_at: datetime | None = None
    disabled_by: int | None = None


class UserListResponse(SQLModel):
    """Schema for paginated user list response."""

    items: list[UserResponse]
    total: int
    page: int
    per_page: int


class AuthResponse(SQLModel):
    """Schema for auth response (login/register)."""

    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class ErrorResponse(SQLModel):
    """Standard error response."""

    error: "ErrorDetail"


class ErrorDetail(SQLModel):
    """Error detail in response."""

    code: str
    message: str
    details: dict | None = None


# API Key schemas


class ApiKeyCreate(SQLModel):
    """Schema for creating an API key."""

    name: str = Field(..., min_length=1, max_length=64)
    expires_in: str | None = Field(
        default=None,
        description="Duration like '30d', '1h', '6m'",
    )


class ApiKeyResponse(UtcSerializeMixin):
    """Schema for API key in list responses (no secret, no hash)."""

    id: int
    name: str
    key_prefix: str
    expires_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime


class ApiKeyCreateResponse(UtcSerializeMixin):
    """Schema for create API key response (includes plaintext key once)."""

    id: int
    name: str
    key: str
    key_prefix: str
    expires_at: datetime | None
    created_at: datetime
    display_label: str | None = None
    agent_key: str | None = None
    client_type: str | None = None
    notes: str | None = None
    default_team_id: int | None = None
    default_visibility: str | None = None
    delete_policy: str = "any"
    scopes: list[str] | None = None


# Admin schemas


class EntryStats(UtcSerializeMixin):
    total: int
    public: int
    private: int
    expired: int
    active: int
    latest_created_at: datetime | None


class ApiKeyStats(SQLModel):
    total: int
    expired: int


class StorageStats(SQLModel):
    data_dir_mb: float
    db_mb: float


class ReadsStats(SQLModel):
    total: int = 0
    today: int = 0
    by_action: dict[str, int] = {}
    by_channel: dict[str, int] = {}
    by_source: dict[str, int] = {}


class AdminStatsResponse(SQLModel):
    users: int
    entries: EntryStats
    api_keys: ApiKeyStats
    storage: StorageStats
    reads: ReadsStats | None = None


class AdminCleanupResponse(SQLModel):
    archived_count: int = 0
    archived_slugs: list[str] = Field(default_factory=list)
    deleted_count: int = 0
    deleted_slugs: list[str] = Field(default_factory=list)
    freed_mb: float = 0.0
    reads_cleaned: int = 0


class ResetPasswordRequest(SQLModel):
    new_password: str = Field(..., min_length=8, max_length=72)


class DisableUserRequest(SQLModel):
    reason: str | None = Field(default=None, max_length=500)


class ChangePasswordRequest(SQLModel):
    old_password: str = Field(..., min_length=1, max_length=72)
    new_password: str = Field(..., min_length=8, max_length=72)


class UpdateProfileRequest(SQLModel):
    display_name: str | None = Field(default=None, max_length=64)


# Share schemas


class ShareCreateRequest(SQLModel):
    expires_in: str | None = Field(
        default="7d",
        description="Duration: 1h, 24h, 7d, 30d, or 0 for permanent",
    )
    max_views: int | None = Field(
        default=None,
        ge=1,
        le=100000,
        description="Max view count. null = unlimited",
    )
    pinned_version: int | None = Field(
        default=None,
        ge=1,
        description="Optional revision version to pin this share link to. Defaults to current head_version for new shares.",
    )
    confirm_exposure: bool = Field(
        default=False,
        description="Explicitly confirm exposure when sharing a historical revision containing unpublished files.",
    )


class ShareResponse(UtcSerializeMixin):
    id: int
    token_prefix: str
    expires_at: datetime | None
    max_views: int | None
    view_count: int
    created_by: int
    created_at: datetime
    revoked_at: datetime | None
    pinned_version: int | None = None


class ShareCreateResponse(ShareResponse):
    share_url: str


class ShareListResponse(SQLModel):
    shares: list[ShareResponse]
    total: int


class ShareRevokeRequest(SQLModel):
    share_ids: list[int] = Field(..., min_length=1)


class BackupMetadata(SQLModel):
    version: str
    timestamp: str
    file_checksums: dict[str, str]


class ConflictInfo(SQLModel):
    type: str
    value: str
    backup_id: int | None = None


class RestorePreview(SQLModel):
    entry_count: int
    user_count: int
    api_key_count: int
    share_count: int
    read_count: int
    read_stats_count: int = 0
    team_count: int = 0
    team_member_count: int = 0
    star_count: int = 0
    tombstone_count: int = 0
    conflicts: list[ConflictInfo]
    version_check: str


class RestoreResult(SQLModel):
    users_imported: int
    entries_imported: int
    files_imported: int
    api_keys_imported: int
    shares_imported: int
    reads_imported: int
    read_stats_imported: int = 0
    teams_imported: int = 0
    team_members_imported: int = 0
    stars_imported: int = 0
    tombstones_imported: int = 0
    conflicts_resolved: int
    fts_rebuilt: bool
    version_check: str = "compatible"


class UserQuotaResponse(SQLModel):
    """Tenant quota usage and configured limits for current user."""

    used_entries: int = 0
    max_entries: int = 0
    used_files: int = 0
    max_files: int = 0
    used_storage_bytes: int = 0
    max_storage_bytes: int = 0


class AdminTakedownRequest(SQLModel):
    """Request body for admin one-click entry takedown."""

    reason: str = Field(default="admin_takedown", min_length=1, max_length=500)
    disable_owner: bool = Field(default=False)


class AdminTakedownResponse(UtcSerializeMixin):
    """Response for admin one-click entry takedown."""

    slug: str
    takedown: bool = True
    reason: str
    owner_id: int | None = None
    owner_disabled: bool = False
    revoked_shares: int = 0
    deleted_files: int = 0
    takedown_at: datetime


class UploadSessionStatus(str, Enum):
    """Lifecycle status of a stateful short-lived upload session (G13-W1)."""

    ACTIVE = "active"
    COMPLETED = "completed"
    REVOKED = "revoked"
    EXPIRED = "expired"


class UploadSession(SQLModel, table=True):
    """Stateful short-lived single-entry append-only upload session (G13-W1)."""

    __tablename__ = "upload_sessions"

    id: int | None = Field(default=None, primary_key=True)
    entry_id: int = Field(foreign_key="entries.id", index=True)
    created_by: int | None = Field(default=None, foreign_key="users.id", index=True)
    credential_id: int | None = Field(default=None)
    token_prefix: str = Field(max_length=24, index=True)
    token_hash: str = Field(max_length=64, unique=True, index=True)
    status: str = Field(default=UploadSessionStatus.ACTIVE.value, max_length=20, index=True)
    max_requests: int = Field(default=10)
    request_count: int = Field(default=0)
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=False), nullable=False),
    )
    completed_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    revoked_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )


class UploadSessionIdempotency(SQLModel, table=True):
    """Per-session idempotency record bound to payload fingerprint (G13-W1)."""

    __tablename__ = "upload_session_idempotency"
    __table_args__ = (
        UniqueConstraint("session_id", "idempotency_key", name="uq_upload_session_idem_key"),
    )

    id: int | None = Field(default=None, primary_key=True)
    session_id: int = Field(foreign_key="upload_sessions.id", index=True)
    idempotency_key: str = Field(max_length=128)
    payload_fingerprint: str = Field(max_length=64)
    response_json: str
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )


class CreateUploadSessionRequest(SQLModel):
    """Request body for POST /api/v1/entries/{slug}/upload-sessions."""

    ttl_seconds: int = Field(default=600, ge=60, le=1800)
    max_requests: int = Field(default=10, ge=1, le=30)


class UploadSessionCreatedResponse(UtcSerializeMixin):
    """One-time response when issuing a short-lived upload session."""

    session_id: int
    entry_slug: str
    token_prefix: str
    upload_token: str
    api_upload_url: str
    complete_url: str
    status: str
    max_requests: int
    request_count: int
    created_at: datetime
    expires_at: datetime
    max_file_size_bytes: int | None = None
    max_entry_size_bytes: int | None = None
    current_entry_size_bytes: int | None = None
    remaining_entry_size_bytes: int | None = None


class UploadSessionMetadataResponse(UtcSerializeMixin):
    """Non-secret metadata for an upload session (never exposes plaintext token)."""

    session_id: int
    token_prefix: str
    status: str
    max_requests: int
    request_count: int
    created_at: datetime
    expires_at: datetime
    completed_at: datetime | None = None
    revoked_at: datetime | None = None


class UploadSessionListResponse(SQLModel):
    """List response for GET /api/v1/entries/{slug}/upload-sessions."""

    items: list[UploadSessionMetadataResponse]
    total: int


class UploadSessionAddedFile(SQLModel):
    """Minimal added file descriptor in upload session receipt."""

    path: str
    filename: str
    size: int
    sha256: str


class UploadSessionUploadReceipt(SQLModel):
    """Minimal receipt for POST /api/v1/upload-sessions/files (no private entry leak)."""

    entry_slug: str
    entry_url: str
    session_status: str
    remaining_requests: int
    added_files: list[UploadSessionAddedFile]


class UploadSessionCompleteResponse(UtcSerializeMixin):
    """Response for POST /api/v1/upload-sessions/complete."""

    session_id: int
    entry_slug: str
    status: str
    completed_at: datetime


class DownloadSessionStatus(str, Enum):
    """Lifecycle status of a scoped short-lived read-only download session (G15-T102)."""

    ACTIVE = "active"
    EXHAUSTED = "exhausted"
    REVOKED = "revoked"
    EXPIRED = "expired"


class DownloadSession(SQLModel, table=True):
    """Scoped short-lived single-entry read-only download session (G15-T102)."""

    __tablename__ = "download_sessions"

    id: int | None = Field(default=None, primary_key=True)
    entry_id: int = Field(foreign_key="entries.id", index=True)
    created_by: int | None = Field(default=None, foreign_key="users.id", index=True)
    credential_id: int | None = Field(default=None)
    credential_auth_type: str | None = Field(default=None, max_length=32)
    token_prefix: str = Field(max_length=24, index=True)
    token_hash: str = Field(max_length=64, unique=True, index=True)
    status: str = Field(default=DownloadSessionStatus.ACTIVE.value, max_length=20, index=True)
    max_requests: int = Field(default=20)
    request_count: int = Field(default=0)
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=False), nullable=False),
    )
    last_used_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    revoked_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    locked_version: int | None = Field(
        default=None,
        sa_column_kwargs={"nullable": True},
    )


class CreateDownloadSessionRequest(SQLModel):
    """Request body for POST /api/v1/entries/{slug}/download-sessions."""

    ttl_seconds: int = Field(default=900, ge=60, le=3600)
    max_requests: int = Field(default=20, ge=1, le=200)
    version: int | None = Field(default=None, ge=1)


class DownloadSessionCreatedResponse(UtcSerializeMixin):
    """One-time response when issuing a short-lived read-only download session."""

    session_id: int
    entry_slug: str
    token_prefix: str
    download_token: str
    file_download_url_template: str
    archive_download_url: str
    status: str
    max_requests: int
    request_count: int
    created_at: datetime
    expires_at: datetime
    locked_version: int | None = None


class DownloadSessionMetadataResponse(UtcSerializeMixin):
    """Non-secret metadata for a download session (never exposes plaintext token)."""

    session_id: int
    token_prefix: str
    status: str
    max_requests: int
    request_count: int
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    locked_version: int | None = None


class DownloadSessionListResponse(SQLModel):
    """List response for GET /api/v1/entries/{slug}/download-sessions."""

    items: list[DownloadSessionMetadataResponse]
    total: int


class EntryBlob(SQLModel, table=True):
    """Entry-scoped immutable byte object keyed by (entry_id, sha256) (G16)."""

    __tablename__ = "entry_blobs"
    __table_args__ = (
        UniqueConstraint("entry_id", "sha256", name="uq_entry_blobs_entry_sha256"),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    entry_id: int = Field(foreign_key="entries.id", index=True)
    sha256: str = Field(max_length=64)
    storage_key: str = Field(max_length=255)
    size: int = Field(ge=0)
    is_missing: bool = Field(
        default=False,
        sa_column_kwargs={"nullable": False, "server_default": "0"},
    )
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )


class EntryRevision(SQLModel, table=True):
    """Immutable revision metadata row for an entry (G16)."""

    __tablename__ = "entry_revisions"
    __table_args__ = (
        UniqueConstraint("entry_id", "version", name="uq_entry_revisions_entry_version"),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    entry_id: int = Field(foreign_key="entries.id", index=True)
    version: int = Field(ge=1)
    parent_version: int | None = Field(default=None)
    primary_path: str | None = Field(default=None, max_length=500)
    manifest_sha256: str = Field(max_length=64)
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    created_by: int | None = Field(default=None)
    credential_id: int | None = Field(default=None)
    credential_auth_type: str | None = Field(default=None, max_length=32)
    change_summary: str | None = Field(default=None, max_length=500)
    restored_from_version: int | None = Field(default=None)


class RevisionMember(SQLModel, table=True):
    """File membership snapshot belonging to an EntryRevision (G16)."""

    __tablename__ = "revision_members"
    __table_args__ = (
        UniqueConstraint("revision_id", "path", name="uq_revision_members_rev_path"),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    revision_id: int = Field(foreign_key="entry_revisions.id", index=True)
    path: str = Field(max_length=500)
    blob_id: int | None = Field(default=None, foreign_key="entry_blobs.id", index=True)
    file_id: int | None = Field(default=None, index=True)
    filename: str = Field(max_length=255)
    mime_type: str | None = Field(default=None, max_length=128)
    language: str | None = Field(default=None, max_length=50)
    size: int = Field(ge=0)
    sha256: str = Field(max_length=64)
    line_count: int | None = Field(default=None, ge=0)
    is_binary: bool = Field(
        default=False,
        sa_column_kwargs={"nullable": False, "server_default": "0"},
    )
    is_primary: bool = Field(
        default=False,
        sa_column_kwargs={"nullable": False, "server_default": "0"},
    )


class RevisionIdempotencyReceipt(SQLModel, table=True):
    """Idempotency receipt scoped to (actor_key, entry_uid, operation, idempotency_key) (G16)."""

    __tablename__ = "revision_idempotency_receipts"
    __table_args__ = (
        UniqueConstraint(
            "actor_key",
            "entry_uid",
            "operation",
            "idempotency_key",
            name="uq_revision_idem_receipt",
        ),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    actor_key: str = Field(max_length=128)
    entry_uid: str = Field(max_length=64)
    operation: str = Field(max_length=64)
    idempotency_key: str = Field(max_length=128)
    request_fingerprint: str = Field(max_length=64)
    response_json: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )


class EntryThread(SQLModel, table=True):
    """Anchored review discussion thread scoped to an entry and audience generation (G16 C1)."""

    __tablename__ = "entry_threads"
    __table_args__ = (
        Index("ix_entry_threads_entry_gen_status", "entry_id", "audience_generation", "status"),
        Index("ix_entry_threads_entry_latest_event", "entry_id", "latest_event_id"),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    entry_id: int = Field(foreign_key="entries.id", index=True)
    audience_generation: int = Field(default=1, ge=1)
    target_version: int = Field(ge=1)
    anchor_type: str = Field(max_length=32)
    file_path: str | None = Field(default=None, max_length=500)
    file_sha256: str | None = Field(default=None, max_length=64)
    anchor_payload_json: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    status: str = Field(default="open", max_length=16)
    created_by: int | None = Field(default=None)
    created_by_auth_type: str | None = Field(default=None, max_length=32)
    created_by_credential_id: int | None = Field(default=None)
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    updated_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    resolved_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=False), nullable=True),
    )
    resolved_by: int | None = Field(default=None)
    latest_event_id: int | None = Field(default=None)
    event_count: int = Field(default=0, ge=0)


class ThreadEvent(SQLModel, table=True):
    """Append-only event inside an EntryThread (comment, reply, resolve, reopen) (G16 C1)."""

    __tablename__ = "thread_events"
    __table_args__ = (
        Index("ix_thread_events_thread_id", "thread_id", "id"),
        Index("ix_thread_events_entry_gen_id", "entry_id", "audience_generation", "id"),
        Index("ix_thread_events_entry_idem", "entry_id", "idempotency_key"),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    thread_id: int = Field(foreign_key="entry_threads.id")
    entry_id: int = Field(foreign_key="entries.id", index=True)
    audience_generation: int = Field(default=1, ge=1)
    event_type: str = Field(max_length=16)
    body: str = Field(default="", sa_column=Column(Text, nullable=False))
    body_safe: str = Field(default="", sa_column=Column(Text, nullable=False))
    created_by: int | None = Field(default=None)
    created_by_auth_type: str | None = Field(default=None, max_length=32)
    created_by_credential_id: int | None = Field(default=None)
    created_at: datetime = Field(
        default_factory=now_utc,
        sa_column=Column(
            DateTime(timezone=False),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )
    idempotency_key: str | None = Field(default=None, max_length=128)
    request_hash: str | None = Field(default=None, max_length=64)
    referenced_version: int | None = Field(default=None)
    attachment_ref: str | None = Field(default=None, max_length=500)


CreateEntryResponse.model_rebuild()
