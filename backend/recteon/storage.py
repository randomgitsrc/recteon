"""File storage management for Recteon.

Handles file operations with:
- Atomic writes (temp → rename)
- Path validation (traversal protection)
- Directory structure preservation
- SHA256 content hashing
- Thin StorageBackend protocol & LocalStorageBackend implementation
"""

import contextlib
import hashlib
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from recteon.config import RecteonConfig
from recteon.exceptions import ForbiddenPathError, StorageError

logger = logging.getLogger(__name__)


def _entry_data_dir_for_base(data_dir: Path, entry_id: int) -> Path:
    return data_dir / "default" / str(entry_id)


def _disk_path_for_base(
    data_dir: Path,
    entry_id: int,
    file_path: str | None,
    filename: str,
) -> Path:
    base = _entry_data_dir_for_base(data_dir, entry_id).resolve()
    rel_path = file_path if file_path else filename
    target = (base / rel_path).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise ForbiddenPathError(f"Path escapes entry directory: {file_path or filename}") from None
    return target


def get_entry_data_dir(config: RecteonConfig, entry_id: int) -> Path:
    """Get the data directory for an entry.

    Args:
        config: Recteon configuration
        entry_id: Entry ID

    Returns:
        Path to entry data directory
    """
    return _entry_data_dir_for_base(config.data_dir, entry_id)


def get_disk_path(
    config: RecteonConfig,
    entry_id: int,
    file_path: str | None,
    filename: str,
) -> Path:
    """Calculate the disk storage path for a file.

    Preserves directory structure from file_path. Validates that
    the resulting path stays within the entry directory.

    Args:
        config: Recteon configuration
        entry_id: Entry ID
        file_path: Relative path including directories (e.g., "src/main.py")
        filename: Just the filename (e.g., "main.py")

    Returns:
        Absolute path to storage location

    Raises:
        ForbiddenPathError: If path escapes entry directory
    """
    return _disk_path_for_base(config.data_dir, entry_id, file_path, filename)


def validate_local_path(
    config: RecteonConfig,
    local_path: str,
) -> Path:
    """Validate a local path for security.

    Checks:
    1. Path is within allowed directories (allowlist, with data_dir fallback)
    2. Not a symlink (checked before resolve)
    3. File exists and is readable

    Args:
        config: Recteon configuration
        local_path: Path provided by user

    Returns:
        Resolved Path object

    Raises:
        ForbiddenPathError: If path is not allowed
        FileNotFoundError: If file doesn't exist
    """
    original = Path(local_path)

    # SECURITY: Check symlink BEFORE resolve (v2 fix #6)
    if original.is_symlink():
        raise ForbiddenPathError(f"Symlinks not allowed: {local_path}")

    # Resolve to absolute path
    try:
        resolved = original.resolve()
    except (OSError, RuntimeError) as e:
        raise ForbiddenPathError(f"Cannot resolve path: {local_path} ({e})") from e

    # SECURITY: Check allowlist (v2 fix #2) - uses data_dir as fallback if allowed_paths empty
    if not config.is_local_path_allowed(resolved):
        raise ForbiddenPathError(
            f"Path not in allowed directories: {local_path}. "
            f"Configure 'allowed_paths' in ~/.recteon/config.yaml"
        )

    # Check file exists
    if not resolved.is_file():
        raise FileNotFoundError(f"File not found: {local_path}")

    return resolved


def compute_sha256(content: bytes) -> str:
    """Compute SHA256 hash of content.

    Args:
        content: File content as bytes

    Returns:
        Hex digest string (64 characters)
    """
    return hashlib.sha256(content).hexdigest()


def write_file_atomic(
    target_path: Path,
    content: bytes,
) -> None:
    """Write file atomically using temp + rename pattern.

    Creates parent directories if needed. Uses a temp file in the
    same directory as the target to ensure atomic rename.

    Args:
        target_path: Final destination path
        content: File content as bytes

    Raises:
        StorageError: If write fails
    """
    target_path = Path(target_path)

    # Create parent directories
    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise StorageError(f"Cannot create directory: {target_path.parent} ({e})") from e

    # Use temp file in same directory for atomic rename
    temp_fd = None
    temp_path = None

    try:
        # Create temp file in same directory (for atomic rename)
        temp_fd, temp_path_str = tempfile.mkstemp(
            dir=target_path.parent,
            prefix=".tmp_",
            suffix=".write",
        )
        temp_path = Path(temp_path_str)

        # Write content
        try:
            import os

            os.write(temp_fd, content)
            os.fsync(temp_fd)  # Ensure data is on disk
        finally:
            os.close(temp_fd)
            temp_fd = None

        # Atomic rename
        temp_path.rename(target_path)

    except OSError as e:
        # Cleanup temp file on error
        if temp_path and temp_path.exists():
            with contextlib.suppress(OSError):
                temp_path.unlink()
        raise StorageError(f"Failed to write file: {target_path} ({e})") from e

    logger.debug(f"Wrote {len(content)} bytes to {target_path}")


def read_file_content(path: Path, max_size: int | None = None) -> bytes:
    """Read file content with optional size limit.

    Args:
        path: File path
        max_size: Maximum bytes to read (None = unlimited)

    Returns:
        File content as bytes

    Raises:
        StorageError: If read fails or exceeds max_size
    """
    try:
        if max_size is not None:
            # Check size first
            size = path.stat().st_size
            if size > max_size:
                raise StorageError(f"File exceeds size limit: {size} > {max_size} bytes")

        return path.read_bytes()

    except OSError as e:
        raise StorageError(f"Failed to read file: {path} ({e})") from e


def store_content(
    config: RecteonConfig,
    entry_id: int,
    file_path: str | None,
    filename: str,
    content: bytes,
) -> tuple[Path, int, str]:
    """Store file content for an entry.

    Args:
        config: Recteon configuration
        entry_id: Entry ID
        file_path: Relative path (e.g., "src/main.py")
        filename: Just the filename (e.g., "main.py")
        content: File content as bytes

    Returns:
        Tuple of (disk_path, size, sha256)
    """
    # Calculate target path (validates path traversal)
    target = get_disk_path(config, entry_id, file_path, filename)

    # Compute hash before write
    sha256 = compute_sha256(content)

    # Atomic write
    write_file_atomic(target, content)

    return target, len(content), sha256


def store_local_file(
    config: RecteonConfig,
    entry_id: int,
    file_path: str | None,
    filename: str,
    local_path: str,
) -> tuple[Path, int, str]:
    """Store a file from local filesystem.

    Validates local_path is allowed, then copies to entry directory.

    Args:
        config: Recteon configuration
        entry_id: Entry ID
        file_path: Relative path in entry
        filename: Filename in entry
        local_path: Source path on local filesystem

    Returns:
        Tuple of (disk_path, size, sha256)

    Raises:
        ForbiddenPathError: If local_path not allowed
    """
    # Validate local path (v2 fix #2 - allowlist check)
    source = validate_local_path(config, local_path)

    # Read source
    content = read_file_content(source)

    # Store in entry directory
    return store_content(config, entry_id, file_path, filename, content)


def _delete_entry_blob_dir(data_dir: Path, entry_id: int) -> None:
    """Delete entry-scoped immutable blob directory (including .staging)."""
    blob_dir = Path(data_dir) / ".blobs" / str(entry_id)
    if blob_dir.exists():
        try:
            shutil.rmtree(blob_dir)
            logger.info(f"Deleted entry blob directory: {blob_dir}")
        except OSError as e:
            logger.error(f"Failed to delete entry blob directory: {blob_dir} ({e})")
            raise StorageError(f"Failed to delete entry blob files: {e}") from e


def delete_entry_files(config: RecteonConfig, entry_id: int) -> None:
    """Delete all files and immutable history blobs for an entry.

    Args:
        config: Recteon configuration
        entry_id: Entry ID
    """
    entry_dir = get_entry_data_dir(config, entry_id)

    if entry_dir.exists():
        try:
            shutil.rmtree(entry_dir)
            logger.info(f"Deleted entry directory: {entry_dir}")
        except OSError as e:
            logger.error(f"Failed to delete entry directory: {entry_dir} ({e})")
            raise StorageError(f"Failed to delete entry files: {e}") from e
    _delete_entry_blob_dir(config.data_dir, entry_id)


def read_entry_file(
    config: RecteonConfig,
    entry_id: int,
    file_path: str | None,
    filename: str,
) -> bytes:
    """Read a file from an entry.

    Args:
        config: Recteon configuration
        entry_id: Entry ID
        file_path: Relative path
        filename: Filename

    Returns:
        File content as bytes
    """
    disk_path = get_disk_path(config, entry_id, file_path, filename)

    if not disk_path.exists():
        raise FileNotFoundError(f"File not found: {disk_path}")

    return read_file_content(disk_path)


def entry_file_exists(
    config: RecteonConfig,
    entry_id: int,
    file_path: str | None,
    filename: str,
) -> bool:
    """Check if a file exists in an entry.

    Args:
        config: Recteon configuration
        entry_id: Entry ID
        file_path: Relative path
        filename: Filename

    Returns:
        True if file exists
    """
    try:
        disk_path = get_disk_path(config, entry_id, file_path, filename)
        return disk_path.is_file()
    except ForbiddenPathError:
        return False


def get_entry_size(config: RecteonConfig, entry_id: int) -> int:
    """Get total size of all files in an entry.

    Args:
        config: Recteon configuration
        entry_id: Entry ID

    Returns:
        Total size in bytes
    """
    entry_dir = get_entry_data_dir(config, entry_id)

    if not entry_dir.exists():
        return 0

    total = 0
    for path in entry_dir.rglob("*"):
        if path.is_file():
            total += path.stat().st_size

    return total


def get_entry_file_count(config: RecteonConfig, entry_id: int) -> int:
    """Get number of files in an entry.

    Args:
        config: Recteon configuration
        entry_id: Entry ID

    Returns:
        File count
    """
    entry_dir = get_entry_data_dir(config, entry_id)

    if not entry_dir.exists():
        return 0

    count = 0
    for path in entry_dir.rglob("*"):
        if path.is_file():
            count += 1

    return count


@runtime_checkable
class StorageBackend(Protocol):
    """Thin storage backend interface for entry artifact persistence."""

    def get_entry_data_dir(self, entry_id: int) -> Path:
        ...

    def get_disk_path(
        self,
        entry_id: int,
        filename: str,
        file_path: str | None = None,
    ) -> Path:
        ...

    def write_file(
        self,
        entry_id: int,
        filename: str,
        content: bytes,
        file_path: str | None = None,
    ) -> Path:
        ...

    def read_file(
        self,
        entry_id: int,
        filename: str,
        file_path: str | None = None,
    ) -> bytes:
        ...

    def delete_entry_files(self, entry_id: int) -> None:
        ...

    def file_exists(
        self,
        entry_id: int,
        filename: str,
        file_path: str | None = None,
    ) -> bool:
        ...

    def get_entry_size(self, entry_id: int) -> int:
        ...

    def get_entry_file_count(self, entry_id: int) -> int:
        ...


class LocalStorageBackend:
    """Local filesystem implementation of StorageBackend."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)

    def get_entry_data_dir(self, entry_id: int) -> Path:
        return _entry_data_dir_for_base(self.data_dir, entry_id)

    def get_disk_path(
        self,
        entry_id: int,
        filename: str,
        file_path: str | None = None,
    ) -> Path:
        return _disk_path_for_base(self.data_dir, entry_id, file_path, filename)

    def write_file(
        self,
        entry_id: int,
        filename: str,
        content: bytes,
        file_path: str | None = None,
    ) -> Path:
        target = self.get_disk_path(entry_id, filename, file_path)
        write_file_atomic(target, content)
        return target

    def read_file(
        self,
        entry_id: int,
        filename: str,
        file_path: str | None = None,
    ) -> bytes:
        disk_path = self.get_disk_path(entry_id, filename, file_path)
        if not disk_path.exists():
            raise FileNotFoundError(f"File not found: {disk_path}")
        return read_file_content(disk_path)

    def delete_entry_files(self, entry_id: int) -> None:
        entry_dir = self.get_entry_data_dir(entry_id)
        if entry_dir.exists():
            try:
                shutil.rmtree(entry_dir)
                logger.info(f"Deleted entry directory: {entry_dir}")
            except OSError as e:
                logger.error(f"Failed to delete entry directory: {entry_dir} ({e})")
                raise StorageError(f"Failed to delete entry files: {e}") from e
        _delete_entry_blob_dir(self.data_dir, entry_id)

    def file_exists(
        self,
        entry_id: int,
        filename: str,
        file_path: str | None = None,
    ) -> bool:
        try:
            disk_path = self.get_disk_path(entry_id, filename, file_path)
            return disk_path.is_file()
        except ForbiddenPathError:
            return False

    def get_entry_size(self, entry_id: int) -> int:
        entry_dir = self.get_entry_data_dir(entry_id)
        if not entry_dir.exists():
            return 0
        total = 0
        for path in entry_dir.rglob("*"):
            if path.is_file():
                total += path.stat().st_size
        return total

    def get_entry_file_count(self, entry_id: int) -> int:
        entry_dir = self.get_entry_data_dir(entry_id)
        if not entry_dir.exists():
            return 0
        count = 0
        for path in entry_dir.rglob("*"):
            if path.is_file():
                count += 1
        return count


class StorageManager:
    """High-level storage manager that delegates file persistence to a StorageBackend."""

    def __init__(
        self,
        config: RecteonConfig | None = None,
        data_dir: Path | None = None,
        backend: StorageBackend | None = None,
    ):
        """Initialize storage manager.

        Args:
            config: Recteon configuration (uses data_dir from config)
            data_dir: Direct path to data directory (alternative to config)
            backend: Optional custom StorageBackend instance (defaults to LocalStorageBackend)
        """
        if config:
            self.config = config
            self.data_dir = config.data_dir
        elif data_dir:
            self.config = None
            self.data_dir = data_dir
        elif backend is not None and hasattr(backend, "data_dir"):
            self.config = None
            self.data_dir = backend.data_dir
        else:
            raise ValueError("Either config, data_dir, or backend must be provided")

        self.backend: StorageBackend = (
            backend if backend is not None else LocalStorageBackend(self.data_dir)
        )

    def get_entry_data_dir(self, entry_id: int) -> Path:
        """Get the data directory for an entry."""
        return self.backend.get_entry_data_dir(entry_id)

    def get_disk_path(
        self,
        entry_id: int,
        filename: str,
        file_path: str | None = None,
    ) -> Path:
        """Calculate the disk storage path for a file."""
        return self.backend.get_disk_path(entry_id, filename, file_path=file_path)

    def write_file(
        self,
        entry_id: int,
        filename: str,
        content: bytes,
        file_path: str | None = None,
    ) -> Path:
        """Write file content for an entry."""
        return self.backend.write_file(entry_id, filename, content, file_path=file_path)

    def read_file(
        self,
        entry_id: int,
        filename: str,
        file_path: str | None = None,
    ) -> bytes:
        """Read a file from an entry."""
        return self.backend.read_file(entry_id, filename, file_path=file_path)

    def delete_entry_files(self, entry_id: int) -> None:
        """Delete all files and immutable history blobs for an entry."""
        self.backend.delete_entry_files(entry_id)
        _delete_entry_blob_dir(self.data_dir, entry_id)

    def file_exists(
        self,
        entry_id: int,
        filename: str,
        file_path: str | None = None,
    ) -> bool:
        """Check if a file exists in an entry."""
        return self.backend.file_exists(entry_id, filename, file_path=file_path)

    def get_entry_size(self, entry_id: int) -> int:
        """Get total size of all files in an entry."""
        return self.backend.get_entry_size(entry_id)

    def get_entry_file_count(self, entry_id: int) -> int:
        """Get number of files in an entry."""
        return self.backend.get_entry_file_count(entry_id)

    def compute_sha256(self, content: bytes) -> str:
        """Compute SHA256 hash of content."""
        return compute_sha256(content)

    def get_blob_path(self, entry_id: int, storage_key: str) -> Path:
        """Resolve disk path for an immutable blob or legacy storage_key."""
        return get_blob_disk_path_for_base(self.data_dir, entry_id, storage_key)

    def stage_blob(self, entry_id: int, content: bytes) -> "StagedBlob":
        """Stage bytes to a temp file with streaming sha256 and fsync."""
        return stage_blob_atomic(self.data_dir, entry_id, content)

    def promote_blob(self, entry_id: int, staged: "StagedBlob") -> tuple[Path, bool]:
        """Atomically promote a staged blob into its immutable path without overwriting."""
        return promote_staged_blob(self.data_dir, entry_id, staged)

    def read_blob(self, entry_id: int, storage_key: str) -> bytes:
        """Read bytes for an immutable blob or legacy file reference."""
        disk_path = self.get_blob_path(entry_id, storage_key)
        if not disk_path.is_file():
            raise FileNotFoundError(f"Blob not found: {storage_key}")
        return read_file_content(disk_path)


@dataclass
class StagedBlob:
    """Handle for a durably staged, unpromoted blob temp file."""

    temp_path: Path
    sha256: str
    size: int
    storage_key: str
    promoted: bool = False


def make_blob_storage_key(sha256: str) -> str:
    """Build a server-generated entry-scoped blob storage key decoupled from user paths."""
    digest = sha256.strip().lower()
    if len(digest) != 64 or not all(c in "0123456789abcdef" for c in digest):
        raise StorageError(f"Invalid blob sha256 digest: {sha256!r}")
    return f".blobs/{digest[:2]}/{digest}.blob"


def get_blob_disk_path_for_base(data_dir: Path, entry_id: int, storage_key: str) -> Path:
    """Resolve an entry-scoped blob storage_key or legacy:rel_path to an absolute path."""
    if not storage_key or storage_key.startswith("missing:"):
        raise FileNotFoundError(f"Blob is marked missing: {storage_key}")
    if storage_key.startswith("legacy:"):
        rel_path = storage_key[7:]
        return _disk_path_for_base(data_dir, entry_id, rel_path, Path(rel_path).name)
    base = (Path(data_dir) / ".blobs" / str(entry_id)).resolve()
    rel_key = storage_key[7:] if storage_key.startswith(".blobs/") else storage_key
    target = (base / rel_key).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise ForbiddenPathError(f"Blob storage key escapes entry blob directory: {storage_key}") from None
    return target


def stage_blob_atomic(
    data_dir: Path,
    entry_id: int,
    content: bytes,
    *,
    chunk_size: int = 65536,
) -> StagedBlob:
    """Stage bytes to an entry-scoped temp file with streaming sha256 and fsync."""
    staging_dir = Path(data_dir) / ".blobs" / str(entry_id) / ".staging"
    try:
        staging_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise StorageError(f"Cannot create blob staging directory: {staging_dir} ({e})") from e

    temp_fd: int | None = None
    temp_path: Path | None = None
    hasher = hashlib.sha256()
    view = memoryview(content)
    try:
        temp_fd, temp_path_str = tempfile.mkstemp(
            dir=staging_dir,
            prefix=".stage_",
            suffix=".tmp",
        )
        temp_path = Path(temp_path_str)
        offset = 0
        total = len(view)
        while offset < total:
            chunk = view[offset : offset + chunk_size]
            hasher.update(chunk)
            written = os.write(temp_fd, chunk)
            if written <= 0:
                raise OSError("Short write (0 bytes) while staging blob")
            offset += written
        os.fsync(temp_fd)
        os.close(temp_fd)
        temp_fd = None
    except OSError as e:
        if temp_fd is not None:
            with contextlib.suppress(OSError):
                os.close(temp_fd)
        if temp_path is not None and temp_path.exists():
            with contextlib.suppress(OSError):
                temp_path.unlink()
        raise StorageError(f"Failed to stage blob for entry {entry_id}: {e}") from e

    sha256_hex = hasher.hexdigest()
    return StagedBlob(
        temp_path=temp_path,
        sha256=sha256_hex,
        size=len(content),
        storage_key=make_blob_storage_key(sha256_hex),
        promoted=False,
    )


def promote_staged_blob(data_dir: Path, entry_id: int, staged: StagedBlob) -> tuple[Path, bool]:
    """Promote a staged blob into its immutable target path via os.replace.

    Never overwrites an existing immutable blob: if the target already exists,
    the staged temp file is removed and (target, False) is returned.
    """
    target = get_blob_disk_path_for_base(data_dir, entry_id, staged.storage_key)
    if target.exists():
        with contextlib.suppress(OSError):
            staged.temp_path.unlink(missing_ok=True)
        staged.promoted = True
        return target, False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged.temp_path, target)
    except OSError as e:
        raise StorageError(f"Failed to promote blob {staged.storage_key}: {e}") from e
    staged.promoted = True
    return target, True


def cleanup_staged_blobs(staged_list: list[StagedBlob]) -> None:
    """Best-effort cleanup of unpromoted staged temp files (never touches committed blobs/files)."""
    for staged in staged_list:
        if not staged.promoted:
            with contextlib.suppress(OSError):
                staged.temp_path.unlink(missing_ok=True)
