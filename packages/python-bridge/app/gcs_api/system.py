"""Service info, health check and the shader ratings page."""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from . import core
from .config import STORAGE_MAP

router = APIRouter()

_RATINGS_HTML = (Path(__file__).resolve().parents[1] / "templates" / "shader_ratings.html").read_text(encoding="utf-8")


@router.get("/")
def home():
    return {
        "status": "online",
        "provider": "Google Cloud Storage",
        "benchmark_ready": True,
        "features": ["shader_ratings", "play_tracking", "coordinate_system"],
        "endpoints": {
            "ratings_ui": "/ratings",
            "shaders": "/api/shaders",
            "shader_rate": "/api/shaders/{id}/rate",
            "shader_play": "/api/shaders/{id}/play",
            "sync_coords": "/api/admin/sync-coordinates"
        }
    }

@router.get("/api/health")
async def health_check():
    """Returns storage manager connection status and per-type index counts."""
    status_report = {}
    for item_type in STORAGE_MAP:
        if item_type == "default":
            continue
        try:
            index_data = await core.asset_service.read_index(item_type)
            status_report[item_type] = {
                "count": len(index_data),
                "status": "connected"
            }
        except Exception as e:
            status_report[item_type] = {"count": 0, "status": "error", "error": str(e)}
    return {
        "status": "online",
        "gcs_connected": core.bucket is not None,
        "storage": status_report
    }


# ========================= SHADER RATINGS UI =========================
@router.get("/ratings", response_class=HTMLResponse)
async def ratings_ui():
    """Serves the interactive star rating interface."""
    return _RATINGS_HTML
