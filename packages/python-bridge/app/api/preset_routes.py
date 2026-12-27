"""Cached preset index endpoints (rescan, random, stats); the index lives in app.presets."""

import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request

from .. import presets
from ..config import settings

router = APIRouter()


@router.post("/presets/rescan")
async def rescan_presets():
    """Rebuild cached indexes for all preset directories."""
    counts = await presets.scan_presets()
    return {
        "success": True,
        "dirs": counts,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/presets/random")
async def get_random_preset(dir: Optional[str] = Query("any"), request: Request = None):
    """Return a random preset from the cached index, falling back to local disk.

    Query param `dir` can be: milk, milkLRG, milkMED, milkSML, custom_milk, or any.
    """
    # Auto-load index on first request if not already in memory
    if not presets._preset_index:
        presets.load_index()

    result = presets.get_random_preset(dir_name=dir if dir != "any" else None)

    # If the cached index has a result, prefer a local URL when the file exists
    if result:
        local_path = Path(settings.presets_dir) / result["dir"] / result["filename"]
        if local_path.exists():
            base = str(request.base_url).rstrip("/") if request else ""
            result["url"] = f"{base}/api/presets/{result['dir']}/{result['filename']}"

    # Fallback: scan local directories directly if cache is empty
    if not result:
        candidates = []
        dirs_to_check = [dir] if dir != "any" else [d for d in presets.PRESET_DIRS if d != "custom_milk"]
        for d in dirs_to_check:
            if d not in presets.PRESET_DIRS:
                continue
            preset_dir = Path(settings.presets_dir) / d
            if preset_dir.exists():
                for f in preset_dir.glob("*.milk"):
                    candidates.append((d, f.name))
        if candidates:
            chosen_dir, chosen_file = random.choice(candidates)
            base = str(request.base_url).rstrip("/") if request else ""
            result = {
                "dir": chosen_dir,
                "filename": chosen_file,
                "url": f"{base}/api/presets/{chosen_dir}/{chosen_file}",
            }

    if not result:
        raise HTTPException(
            status_code=503,
            detail="Preset index is empty and no local presets found. Run POST /api/presets/rescan first.",
        )
    return result


@router.get("/presets/stats")
async def get_preset_stats():
    """Return current preset index statistics."""
    if not presets._preset_index:
        presets.load_index()
    return presets.get_index_stats()
