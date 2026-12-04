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
import shutil
import tempfile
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


def delete_entry_files(config: RecteonConfig, entry_id: int) -> None:
    """Delete all files for an entry.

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
        """Delete all files for an entry."""
        self.backend.delete_entry_files(entry_id)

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
