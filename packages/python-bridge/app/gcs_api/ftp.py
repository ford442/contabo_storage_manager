"""FTP bridge: fetch ``.wgsl`` shaders from FTP and import them into GCS."""

import io
from datetime import datetime
from ftplib import FTP

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse

from . import core
from .config import FTP_DIR, FTP_ENABLED, FTP_HOST, FTP_PASS, FTP_USER, STORAGE_MAP
from .core import _log_event, cache_get, cache_set, run_io

router = APIRouter()


# --- FTP HELPERS ---
def _fetch_ftp_file_sync(filename: str) -> str:
    """Connect to FTP, download a .wgsl file, return as UTF-8 string."""
    ftp = FTP(FTP_HOST)
    try:
        ftp.login(FTP_USER, FTP_PASS)
        ftp.cwd(FTP_DIR)
        buffer = io.BytesIO()
        ftp.retrbinary(f"RETR {filename}", buffer.write)
        buffer.seek(0)
        return buffer.read().decode("utf-8")
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()

def _list_ftp_files_sync() -> list:
    """List all .wgsl files on the FTP server."""
    ftp = FTP(FTP_HOST)
    try:
        ftp.login(FTP_USER, FTP_PASS)
        ftp.cwd(FTP_DIR)
        files = ftp.nlst()
        return [f for f in files if f.endswith(".wgsl")]
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()


# ========================= FTP BRIDGE ENDPOINTS =========================

@router.head("/api/shaders/{shader_id}/wgsl")
@router.get("/api/shaders/{shader_id}/wgsl", response_class=PlainTextResponse)
async def get_shader_wgsl(shader_id: str):
    """Returns raw WGSL text for direct consumption by WebGPU renderer.
    Resolution order: memory cache → GCS bucket → FTP server."""
    cache_key = f"shader_wgsl:{shader_id}"
    cached = await cache_get(cache_key)
    if cached:
        return PlainTextResponse(cached, media_type="text/plain")

    # Try GCS
    config = STORAGE_MAP["shader"]
    blob_path = f"{config['folder']}{shader_id}.wgsl"
    blob = core.bucket.blob(blob_path)
    if await run_io(blob.exists):
        code = await run_io(blob.download_as_text)
        await cache_set(cache_key, code, ttl=3600)
        return PlainTextResponse(code, media_type="text/plain")

    # Fallback to FTP
    if FTP_ENABLED:
        try:
            code = await run_io(_fetch_ftp_file_sync, f"{shader_id}.wgsl")
            await cache_set(cache_key, code, ttl=3600)
            return PlainTextResponse(code, media_type="text/plain")
        except Exception:
            pass

    raise HTTPException(404, f"Shader {shader_id} not found")

@router.get("/api/ftp/shaders/{filename}")
async def get_ftp_shader(filename: str):
    """Fetch a shader directly from FTP with cache. Returns JSON with code and metadata."""
    if not FTP_ENABLED:
        raise HTTPException(503, "FTP not configured")
    if not filename.endswith(".wgsl"):
        filename += ".wgsl"
    cache_key = f"ftp_shader_code:{filename}"
    cached = await cache_get(cache_key)
    if cached:
        return {"source": "cache", "filename": filename, "code": cached}
    try:
        code = await run_io(_fetch_ftp_file_sync, filename)
        await cache_set(cache_key, code, ttl=3600)
        return {"source": "ftp", "filename": filename, "code": code}
    except Exception as e:
        _log_event("ftp_fetch_failed", level="error", filename=filename, error=str(e))
        raise HTTPException(500, f"Failed to fetch shader from FTP: {str(e)}")

@router.post("/api/admin/sync-ftp-to-gcs")
async def sync_ftp_to_gcs():
    """Scan FTP directory and import missing .wgsl shaders into GCS bucket."""
    if not FTP_ENABLED:
        raise HTTPException(503, "FTP not configured")
    config = STORAGE_MAP["shader"]
    report = {"added": 0, "skipped": 0, "errors": []}

    try:
        ftp_files = await run_io(_list_ftp_files_sync)
        index = await core.asset_service.read_index("shader")
        existing = {item.get("filename", "") for item in index}

        for fname in ftp_files:
            if fname in existing:
                report["skipped"] += 1
                continue
            try:
                code = await run_io(_fetch_ftp_file_sync, fname)
                blob = core.bucket.blob(f"{config['folder']}{fname}")
                await run_io(blob.upload_from_string, code, content_type="text/plain")
                shader_id = fname.replace(".wgsl", "")
                index.insert(0, {
                    "id": shader_id,
                    "name": shader_id.replace("-", " ").title(),
                    "filename": fname,
                    "author": "ftp-import",
                    "date": datetime.now().strftime("%Y-%m-%d"),
                    "type": "shader",
                    "description": "Imported from FTP",
                    "tags": ["ftp-import"],
                    "stars": 0.0,
                    "rating_count": 0,
                    "play_count": 0,
                    "updated_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                })
                report["added"] += 1
            except Exception as e:
                _log_event("ftp_import_failed", level="error", filename=fname, error=str(e))
                report["errors"].append({"file": fname, "error": str(e)})

        if report["added"] > 0:
            await core.asset_service.write_index("shader", index)

    except Exception as e:
        raise HTTPException(500, f"FTP sync failed: {str(e)}")

    report["total"] = len(index)
    return report
