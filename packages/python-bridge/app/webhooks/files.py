"""Static file serving under ``/files``."""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from ..config import settings


files_router = APIRouter(prefix="/files", tags=["files"])


# ====================== MIME Types ======================
MIME_MAP = {
    ".flac": "audio/flac",
    ".wav": "audio/wav",
    ".aiff": "audio/aiff",
    ".aif": "audio/aiff",
    ".mid": "audio/midi",
    ".midi": "audio/midi",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".json": "application/json",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    # Tracker modules (mod-player)
    ".mod": "audio/x-mod",
    ".xm": "audio/x-xm",
    ".s3m": "audio/x-s3m",
    ".it": "audio/x-it",
    ".mptm": "audio/x-mod",
}


# ====================== Static File Serving ======================
def _file_cors_headers() -> dict:
    """Headers required for cross-origin / COEP clients (mod-player, flac_player)."""
    return {
        "Accept-Ranges": "bytes",
        "Access-Control-Allow-Origin": "*",
        "Cross-Origin-Resource-Policy": "cross-origin",
        "Cache-Control": "public, max-age=3600",
    }


@files_router.head("/{file_path:path}", summary="HEAD for stored files")
async def head_file(file_path: str):
    """Respond to HEAD requests so browsers can check file existence and size."""
    from fastapi.responses import Response as _Response
    base = Path(settings.files_dir).resolve()
    target = (base / file_path).resolve()
    if not target.is_relative_to(base):
        raise HTTPException(status_code=403, detail="Forbidden")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    suffix = target.suffix.lower()
    media_type = MIME_MAP.get(suffix, "application/octet-stream")
    headers = {
        "Content-Length": str(target.stat().st_size),
        "Content-Type": media_type,
        **_file_cors_headers(),
    }
    return _Response(status_code=200, headers=headers)


@files_router.get("/{file_path:path}", summary="Serve stored files with correct MIME")
async def serve_file(file_path: str):
    """Serve files from the storage directory with proper MIME types."""
    base = Path(settings.files_dir).resolve()
    target = (base / file_path).resolve()

    # Prevent path traversal
    if not target.is_relative_to(base):
        raise HTTPException(status_code=403, detail="Forbidden")

    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Not found")

    suffix = target.suffix.lower()
    media_type = MIME_MAP.get(suffix, "application/octet-stream")

    return FileResponse(target, media_type=media_type, headers=_file_cors_headers())
