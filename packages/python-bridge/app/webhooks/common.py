"""Helpers shared by the webhook submodules."""

import hashlib
import hmac
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import UploadFile

from ..config import settings
from ..ftp_client import ftp_client

logger = logging.getLogger(__name__)


def _today_slug() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

def _ts_slug() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")

def _verify_signature(payload: bytes, signature_header: Optional[str]) -> bool:
    """Verify HMAC signature if WEBHOOK_SECRET is set."""
    if not settings.webhook_secret:
        return True  # Signature check disabled if no secret set
    if not signature_header:
        return False  # Secret is set but no signature provided
    try:
        sig = signature_header.replace("sha256=", "").replace("sha1=", "")
        computed = hmac.new(
            settings.webhook_secret.encode(), payload, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(sig, computed)
    except Exception:
        return False

async def _save_upload(upload: UploadFile, rel_dir: str, remote_rel_dir: Optional[str] = None) -> dict:
    """Save file locally + optionally upload to external SFTP via paramiko."""
    base_dir = Path(settings.files_dir) / rel_dir
    base_dir.mkdir(parents=True, exist_ok=True)

    # Safe filename
    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in (upload.filename or "file"))
    timestamp = _ts_slug()
    filename = f"{timestamp}_{safe_name}"

    local_path = base_dir / filename

    # Save locally
    with open(local_path, "wb") as f:
        content = await upload.read()
        f.write(content)

    local_rel_path = f"{rel_dir}/{filename}"
    remote_rel_path = f"{remote_rel_dir}/{filename}" if remote_rel_dir else local_rel_path

    # Upload to external storage via paramiko (if configured) — non-fatal on failure,
    # since the file is already saved locally and served from storage.noahcohn.com/files/
    remote_path = None
    try:
        remote_path = await ftp_client.upload(local_path, remote_rel_path)
    except Exception as exc:
        logger.warning("FTP upload failed for %s (non-fatal): %s", local_rel_path, exc)

    return {
        "local_path": local_rel_path,
        "remote_path": remote_path,
        "size_bytes": local_path.stat().st_size
    }
