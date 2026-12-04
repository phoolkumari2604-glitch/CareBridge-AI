"""
CareBridge AI - Secure Short-Lived Signed URLs & Medical Upload Validation
Validates real magic bytes, scans/sanitizes medical uploads, and issues tamper-proof HMAC signed URLs.
"""

import hmac
import hashlib
import time
import os
import io
from PIL import Image
from flask import current_app
from werkzeug.utils import secure_filename
from app.config import UPLOAD_FOLDER

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_MIME_TYPES = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
}

# Magic bytes signatures for strict MIME validation
MAGIC_BYTES = [
    (b"%PDF-", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
]


def detect_real_mime_type(stream_or_bytes: io.BytesIO | bytes) -> str | None:
    """Reads leading header bytes to determine the true MIME type."""
    if isinstance(stream_or_bytes, bytes):
        header = stream_or_bytes[:16]
    else:
        pos = stream_or_bytes.tell()
        stream_or_bytes.seek(0)
        header = stream_or_bytes.read(16)
        stream_or_bytes.seek(pos)

    for magic, mime in MAGIC_BYTES:
        if header.startswith(magic):
            return mime
    return None


def sanitize_and_save_upload(file_storage, base_filename_prefix: str) -> tuple[str, str, int, str]:
    """
    Validates size and true magic bytes, sanitizes image EXIF data,
    and saves to secure storage.
    Returns: (stored_filename, mime_type, file_size, original_filename)
    Raises: ValueError on validation failure.
    """
    orig_name = secure_filename(file_storage.filename or "medical_record")

    # Read content
    content = file_storage.read()
    file_size = len(content)

    if file_size > MAX_FILE_SIZE_BYTES:
        raise ValueError(f"File '{orig_name}' exceeds maximum allowed size of 10 MB.")

    if file_size < 4:
        raise ValueError("Uploaded file is empty or corrupted.")

    real_mime = detect_real_mime_type(content)
    if not real_mime or real_mime not in ALLOWED_MIME_TYPES:
        raise ValueError(
            f"Invalid file type for '{orig_name}'. Only PDF, JPEG, and PNG files are accepted."
        )

    # Sanitize image uploads by stripping EXIF / metadata
    clean_bytes = content
    if real_mime in {"image/jpeg", "image/png"}:
        try:
            image = Image.open(io.BytesIO(content))
            out_buf = io.BytesIO()
            fmt = "JPEG" if real_mime == "image/jpeg" else "PNG"
            # Re-encode without EXIF
            data = list(image.getdata())
            image_without_exif = Image.new(image.mode, image.size)
            image_without_exif.putdata(data)
            image_without_exif.save(out_buf, format=fmt)
            clean_bytes = out_buf.getvalue()
            file_size = len(clean_bytes)
        except Exception as e:
            # If re-encoding fails, preserve original bytes if verified valid
            print(f"[Warning] Image EXIF stripping bypassed: {e}")
            clean_bytes = content

    ext = ALLOWED_MIME_TYPES[real_mime]
    stored_filename = f"{base_filename_prefix}_{int(time.time())}{ext}"
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    full_path = os.path.join(UPLOAD_FOLDER, stored_filename)

    with open(full_path, "wb") as f:
        f.write(clean_bytes)

    return stored_filename, real_mime, file_size, orig_name


def _get_signing_secret() -> bytes:
    key = getattr(current_app, "secret_key", None) or "carebridge_hmac_signing_key_2026"
    if isinstance(key, str):
        return key.encode("utf-8")
    return bytes(key)


def generate_signed_token(attachment_id: str, expires_in_seconds: int = 900) -> tuple[str, int]:
    """Generates an HMAC-SHA256 signature token valid for expires_in_seconds (default 15 minutes)."""
    expires_at = int(time.time()) + expires_in_seconds
    data = f"{attachment_id}:{expires_at}".encode("utf-8")
    sig = hmac.new(_get_signing_secret(), data, hashlib.sha256).hexdigest()
    return f"{expires_at}.{sig}", expires_at


def verify_signed_token(attachment_id: str, token: str) -> bool:
    """Verifies that the signed URL token has not expired and has a valid HMAC signature."""
    if not token or "." not in token:
        return False
    try:
        parts = token.split(".")
        if len(parts) != 2:
            return False
        expires_at = int(parts[0])
        sig = parts[1]

        if time.time() > expires_at:
            return False  # Expired

        data = f"{attachment_id}:{expires_at}".encode("utf-8")
        expected = hmac.new(_get_signing_secret(), data, hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)
    except Exception:
        return False


def build_signed_url(attachment_id: str, expires_in_seconds: int = 900) -> str:
    """Generates the absolute-relative signed URL path for loading the attachment."""
    token, _ = generate_signed_token(attachment_id, expires_in_seconds)
    return f"/api/attachments/stream/{attachment_id}?token={token}"
