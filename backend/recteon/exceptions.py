"""Exception hierarchy for Recteon.

All exceptions inherit from RecteonError and provide:
- status_code: HTTP status code for API responses
- error_code: Machine-readable error code for clients
- message: Human-readable description
"""


from __future__ import annotations

from typing import Any


class RecteonError(Exception):
    """Base exception for all Recteon errors.

    Attributes:
        status_code: HTTP status code (default 500)
        error_code: Machine-readable error code
        message: Human-readable description
        details: Optional structured details for the error response
    """

    status_code: int = 500
    error_code: str = "INTERNAL_ERROR"

    def __init__(self, message: str | None = None, details: Any = None):
        self.message = message or "An unexpected error occurred"
        self.details = details
        super().__init__(self.message)


class ValidationError(RecteonError):
    """Parameter validation failed.

    Raised when request parameters fail validation (missing fields,
    invalid format, etc.).
    """

    status_code = 400
    error_code = "VALIDATION_ERROR"


class InvalidSlugError(RecteonError):
    """Slug format is invalid.

    Raised when slug contains invalid characters or exceeds length limits.
    """

    status_code = 400
    error_code = "INVALID_SLUG"


class ForbiddenPathError(RecteonError):
    """Local path access is forbidden.

    Raised when local_path points to a forbidden directory,
    contains path traversal, or is a symlink.
    """

    status_code = 403
    error_code = "FORBIDDEN_PATH"


class NotFoundError(RecteonError):
    """Resource not found.

    Raised when entry, file, or other resource doesn't exist.
    """

    status_code = 404
    error_code = "NOT_FOUND"


class FileNotFoundError(RecteonError):
    """Local file not found.

    Raised when local_path points to a non-existent file.
    """

    status_code = 404
    error_code = "FILE_NOT_FOUND"


class PayloadTooLargeError(RecteonError):
    """Request payload exceeds size limits.

    Raised when file content, entry size, or other limits are exceeded.
    """

    status_code = 413
    error_code = "PAYLOAD_TOO_LARGE"

    def __init__(
        self,
        message: str | None = None,
        limit_type: str | None = None,
        max_bytes: int | None = None,
        actual_bytes: int | None = None,
    ):
        self.limit_type = limit_type
        self.max_bytes = max_bytes
        self.actual_bytes = actual_bytes
        super().__init__(message)


class ConflictError(RecteonError):
    """Resource conflict.

    Raised when there's a conflict, such as duplicate slug.
    """

    status_code = 409
    error_code = "CONFLICT"


class AuthenticationError(RecteonError):
    """Authentication required or failed.

    Raised when a user is not authenticated or credentials are invalid.
    """

    status_code = 401
    error_code = "NOT_AUTHENTICATED"


class RegistrationError(RecteonError):
    """Registration failed.

    Raised when user registration fails (generic error to prevent enumeration).
    """

    status_code = 400
    error_code = "REGISTRATION_FAILED"


class InvalidCredentialsError(RecteonError):
    """Invalid login credentials.

    Raised when username or password is incorrect (generic to prevent enumeration).
    """

    status_code = 401
    error_code = "INVALID_CREDENTIALS"


class CaptchaInvalidError(RecteonError):
    """Captcha token failed verification.

    Raised when the captcha token is rejected by the captcha service.
    """

    status_code = 401
    error_code = "CAPTCHA_INVALID"


class CaptchaRequiredError(RecteonError):
    """Captcha token is required but missing.

    Raised when captcha is enabled but no captcha_token was supplied.
    """

    status_code = 401
    error_code = "CAPTCHA_REQUIRED"


class CaptchaConfigError(RecteonError):
    """Captcha service is misconfigured.

    Raised when captcha_enabled=true but site_key/secret_key/verify_url are missing.
    """

    status_code = 500
    error_code = "CAPTCHA_CONFIG_ERROR"


class ForbiddenError(RecteonError):
    """Operation not permitted.

    Raised when a user attempts an action they don't have permission for.
    """

    status_code = 403
    error_code = "FORBIDDEN"


class StorageError(RecteonError):
    """File storage operation failed.

    Raised when file read/write/delete operations fail.
    """

    status_code = 500
    error_code = "STORAGE_ERROR"


class DatabaseError(RecteonError):
    """Database operation failed.

    Raised when database operations fail (not covered by other errors).
    """

    status_code = 500
    error_code = "DATABASE_ERROR"


class SchemaMismatchError(RecteonError):
    """Database schema is out of date — missing expected columns."""

    status_code = 500
    error_code = "SCHEMA_MISMATCH"

    def __init__(self, missing_columns: dict[str, list[str]]):
        self.missing_columns = missing_columns
        parts = [f"  {table}: {', '.join(cols)}" for table, cols in missing_columns.items()]
        message = (
            "Database schema is out of date. Missing columns:\n"
            + "\n".join(parts)
            + "\n\nRun: recteon service restart\n"
            + "  (or restart recteon serve if not installed as a service)"
        )
        super().__init__(message)


class ParameterValidationError(RecteonError):
    """Request parameter validation failed (422).

    Used for query/path parameter validation errors that don't fit
    the business-logic ValidationError (400) category.
    """

    status_code = 422
    error_code = "PARAMETER_VALIDATION_ERROR"


class LastAdminError(RecteonError):
    """Attempted to delete the last admin account (409).

    Carries details with confirm_required flag.
    """

    status_code = 409
    error_code = "LAST_ADMIN"


class InvalidPasswordError(RecteonError):
    """Old password verification failed during password change (400)."""

    status_code = 400
    error_code = "INVALID_PASSWORD"


class GoneError(RecteonError):
    """Resource or upload session is permanently unavailable (410)."""

    status_code = 410
    error_code = "GONE"


class TooManyRequestsError(RecteonError):
    """Request quota or rate limit exceeded (429)."""

    status_code = 429
    error_code = "TOO_MANY_REQUESTS"
