import hmac
import os

from fastapi import Header, HTTPException, UploadFile, status

from app.core.config import settings

ALLOWED_MIME_TYPES = {"application/pdf", "image/jpeg", "image/png"}

# File signatures, so a renamed .exe can't pass as a .pdf.
_MAGIC_BYTES = {
    ".pdf": (b"%PDF",),
    ".jpg": (b"\xFF\xD8\xFF",),
    ".jpeg": (b"\xFF\xD8\xFF",),
    ".png": (b"\x89PNG",),
}


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def validate_upload(file: UploadFile, content: bytes) -> str:
    """Check extension, MIME type, size and file signature.  Returns the extension."""
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in settings.ALLOWED_EXTENSIONS:
        raise _bad_request(f"Invalid file type. Allowed: {', '.join(settings.ALLOWED_EXTENSIONS)}")
    if file.content_type not in ALLOWED_MIME_TYPES:
        raise _bad_request(f"Invalid MIME type: {file.content_type}")

    size_mb = len(content) / (1024 * 1024)
    if size_mb > settings.MAX_FILE_SIZE_MB:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File too large. Maximum size: {settings.MAX_FILE_SIZE_MB} MB. Your file: {size_mb:.2f} MB",
        )

    if not content.startswith(_MAGIC_BYTES.get(ext, (b"",))):
        raise _bad_request(f"The file content doesn't look like a {ext.lstrip('.').upper()} file.")
    return ext


def tokens_match(provided: str | None, expected: str | None) -> bool:
    return bool(provided and expected and hmac.compare_digest(provided, expected))


def api_key_auth(x_api_key: str = Header(None)) -> None:
    """Dependency: 401 unless the API key matches (when REQUIRE_API_KEY is on)."""
    if settings.REQUIRE_API_KEY and not tokens_match(x_api_key, settings.API_KEY):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing API key")


def admin_auth(x_admin_token: str = Header(None)) -> None:
    """Dependency: 401 unless the admin token matches (falls back to API_KEY if unset)."""
    if settings.REQUIRE_API_KEY and not tokens_match(x_admin_token, settings.ADMIN_TOKEN or settings.API_KEY):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing admin token")
