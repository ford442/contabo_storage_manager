"""Shader listing, upload, rating, playback tracking and coordinates."""

import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse

from . import core
from .config import STORAGE_MAP
from .core import _log_event, cache_get, cache_set, run_io
from .models import (
    CATEGORY_GROUPS,
    CoordinateSyncPayload,
    MetaPatch,
    ShaderCategory,
    ShaderMeta,
    SortBy,
)

router = APIRouter()


# ========================= SHADER ENDPOINTS =========================

@router.get("/api/shaders", response_model=List[ShaderMeta])
async def list_shaders(
    category: Optional[ShaderCategory] = Query(None),
    min_stars: float = Query(0.0, ge=0, le=5),
    sort_by: SortBy = Query(SortBy.rating)
):
    cache_key = f"shaders:list:{category}:{min_stars}:{sort_by}"
    cached = await cache_get(cache_key)
    if cached:
        return cached

    try:
        index = await core.asset_service.read_index("shader")

        if category:
            index = [
                s for s in index
                if category.value in s.get("tags", [])
                or category.value.lower() in s.get("description", "").lower()
            ]
        if min_stars > 0:
            index = [s for s in index if s.get("stars", 0) >= min_stars]

        reverse = sort_by in [SortBy.rating, SortBy.date, SortBy.last_played]
        if sort_by is SortBy.rating:
            index.sort(key=lambda s: s.get("stars", 0), reverse=reverse)
        elif sort_by is SortBy.date:
            index.sort(key=lambda s: s.get("date", ""), reverse=reverse)
        elif sort_by is SortBy.name:
            index.sort(key=lambda s: s.get("name", "").lower())
        elif sort_by is SortBy.coordinate:
            index.sort(key=lambda s: s.get("coordinate", 9999))

        for shader in index:
            shader.setdefault("stars", 0.0)
            shader.setdefault("rating_count", 0)
            shader.setdefault("play_count", 0)
            if shader.get("thumbnail"):
                thumbnail_path = f"{STORAGE_MAP['shader']['folder']}{shader['thumbnail']}"
                shader["thumbnail_url"] = core.bucket.blob(thumbnail_path).public_url

        await cache_set(cache_key, index, ttl=300)
        return index
    except Exception as e:
        raise HTTPException(500, f"Failed to list shaders: {str(e)}")

@router.get("/api/shaders/categories")
async def list_categories():
    """Return the category hierarchy for UI rendering."""
    return {
        "groups": CATEGORY_GROUPS,
        "all_categories": [c.value for c in ShaderCategory]
    }

@router.post("/api/shaders/upload")
async def upload_shader(
    file: UploadFile = File(...),
    thumbnail: UploadFile = File(None),
    name: str = Form(...),
    description: str = Form(""),
    tags: str = Form(""),
    author: str = Form("ford442"),
    coordinate: Optional[int] = Form(None)
):
    """Upload a .wgsl shader file with metadata."""
    if not file.filename.endswith(".wgsl"):
        raise HTTPException(400, "Only .wgsl files allowed")
    
    shader_id = str(uuid.uuid4())
    storage_filename = f"{shader_id}.wgsl"
    config = STORAGE_MAP["shader"]
    full_path = f"{config['folder']}{storage_filename}"
    
    meta_payload = {
        "name": name,
        "author": author,
        "date": datetime.now().strftime("%Y-%m-%d"),
        "type": "shader",
        "description": description,
        "tags": [t.strip() for t in tags.split(",")] if tags else [],
        "filename": storage_filename,
        "coordinate": coordinate,
        "stars": 0.0,
        "rating_count": 0,
        "play_count": 0,
        "updated_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "thumbnail": None
    }
    meta = core.asset_service.create_meta(meta_payload, "shader", shader_id)

    try:
        blob = core.bucket.blob(full_path)
        await run_io(blob.upload_from_file, file.file, content_type="text/plain")

        if thumbnail is not None:
            if not thumbnail.filename.lower().endswith(".png"):
                raise HTTPException(400, "Only .png thumbnails are supported")
            thumb_path = f"{config['folder']}{shader_id}.png"
            thumb_blob = core.bucket.blob(thumb_path)
            await run_io(thumb_blob.upload_from_file, thumbnail.file, content_type="image/png")
            meta["thumbnail"] = f"{shader_id}.png"
            meta["thumbnail_url"] = thumb_blob.public_url

        index = await core.asset_service.read_index("shader")
        index.insert(0, meta)
        await core.asset_service.write_index("shader", index)
        _log_event("upload_shader", shader_id=shader_id, filename=storage_filename)
        return {"success": True, "id": shader_id, "meta": meta}
    except Exception as e:
        raise HTTPException(500, f"Upload failed: {str(e)}")

@router.get("/api/shaders/{shader_id}", response_model=ShaderMeta)
async def get_shader_meta(shader_id: str):
    """Get shader metadata including stars, rating_count, play_count, coordinate."""
    index = await core.asset_service.read_index("shader")
    entry = next((s for s in index if s.get("id") == shader_id), None)
    if not entry:
        raise HTTPException(404, "Shader not found")

    entry.setdefault("stars", 0.0)
    entry.setdefault("rating_count", 0)
    entry.setdefault("play_count", 0)
    entry.setdefault("coordinate", None)
    if entry.get("thumbnail"):
        thumbnail_path = f"{STORAGE_MAP['shader']['folder']}{entry['thumbnail']}"
        entry["thumbnail_url"] = core.bucket.blob(thumbnail_path).public_url
    return entry

@router.post("/api/shaders/{shader_id}/rate")
async def rate_shader(shader_id: str, stars: float = Form(...)):
    """Rate a shader 1-5 stars. Updates average and count."""
    if not 1 <= stars <= 5:
        raise HTTPException(400, "Stars must be between 1 and 5")

    try:
        index = await core.asset_service.read_index("shader")
        entry = next((s for s in index if s.get("id") == shader_id), None)
        if not entry:
            raise HTTPException(404, "Shader not found")

        current_stars = entry.get("stars", 0.0)
        current_count = entry.get("rating_count", 0)
        new_count = current_count + 1
        new_stars = ((current_stars * current_count) + stars) / new_count

        entry["stars"] = round(new_stars, 2)
        entry["rating_count"] = new_count

        await core.asset_service.write_index("shader", index)
        _log_event("rate_shader", shader_id=shader_id, stars=stars, rating_count=entry["rating_count"])
        return {
            "id": shader_id,
            "stars": entry["stars"],
            "rating_count": entry["rating_count"],
            "your_rating": stars
        }
    except HTTPException:
        raise
    except Exception as e:
        _log_event("rate_shader_failed", level="error", shader_id=shader_id, error=str(e))
        raise HTTPException(500, f"Rating failed: {str(e)}")

@router.post("/api/shaders/{shader_id}/play")
async def record_shader_play(shader_id: str):
    """Record that a shader was played. Increments play_count."""
    now = datetime.now().isoformat()

    try:
        index = await core.asset_service.read_index("shader")
        entry = next((s for s in index if s.get("id") == shader_id), None)
        if not entry:
            raise HTTPException(404, "Shader not found")

        entry["play_count"] = (entry.get("play_count") or 0) + 1
        entry["last_played"] = now

        await core.asset_service.write_index("shader", index)
        _log_event("record_shader_play", shader_id=shader_id, play_count=entry["play_count"])
        return {
            "success": True,
            "id": shader_id,
            "play_count": entry["play_count"],
            "last_played": now
        }
    except HTTPException:
        raise
    except Exception as e:
        _log_event("record_shader_play_failed", level="error", shader_id=shader_id, error=str(e))
        raise HTTPException(500, f"Failed to record play: {str(e)}")

@router.get("/api/shaders/{shader_id}/code")
async def get_shader_code(shader_id: str):
    """Returns the actual .wgsl shader code."""
    entry = next((s for s in await core.asset_service.read_index("shader") if s.get("id") == shader_id), None)
    if not entry:
        raise HTTPException(404, "Shader not found")

    blob_path = f"{STORAGE_MAP['shader']['folder']}{entry['filename']}"
    blob = core.bucket.blob(blob_path)
    if not await run_io(blob.exists):
        raise HTTPException(404, "Shader file not found")

    code = await run_io(blob.download_as_text)
    return {"id": shader_id, "code": code, "name": entry.get("name")}

@router.get("/api/shaders/{shader_id}/thumbnail")
async def get_shader_thumbnail(shader_id: str):
    """Returns the shader thumbnail image if present."""
    entry = next((s for s in await core.asset_service.read_index("shader") if s.get("id") == shader_id), None)
    if not entry or not entry.get("thumbnail"):
        raise HTTPException(404, "Thumbnail not found")

    thumb_path = f"{STORAGE_MAP['shader']['folder']}{entry['thumbnail']}"
    blob = core.bucket.blob(thumb_path)
    if not await run_io(blob.exists):
        raise HTTPException(404, "Thumbnail not found")

    def iterfile():
        with blob.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                yield chunk

    return StreamingResponse(iterfile(), media_type="image/png")

@router.put("/api/shaders/{shader_id}")
@router.post("/api/shaders/{shader_id}/update")
async def update_shader_metadata(shader_id: str, payload: MetaPatch):
    """Update shader metadata (name, rating, coordinate, etc)."""
    try:
        index = await core.asset_service.read_index("shader")
        entry_idx = next((i for i, s in enumerate(index) if s.get("id") == shader_id), -1)
        if entry_idx == -1:
            raise HTTPException(404, "Shader not found")

        entry = index[entry_idx]
        updated = {}
        now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

        if payload.name is not None:
            entry["name"] = payload.name
            updated["name"] = payload.name
        if payload.rating is not None:
            entry["rating"] = payload.rating
            updated["rating"] = payload.rating
        if payload.coordinate is not None:
            entry["coordinate"] = payload.coordinate
            updated["coordinate"] = payload.coordinate
        if payload.tags is not None:
            entry["tags"] = payload.tags
            updated["tags"] = payload.tags
        if payload.params is not None:
            entry["params"] = [p.dict() for p in payload.params]
            updated["params"] = f"{len(payload.params)} parameters"
        if payload.updated_at is not None:
            entry["updated_at"] = payload.updated_at
            updated["updated_at"] = payload.updated_at
        elif updated:
            entry["updated_at"] = now
            updated["updated_at"] = entry["updated_at"]

        if updated:
            await core.asset_service.write_index("shader", index)
            _log_event("update_shader_metadata", shader_id=shader_id, updated=updated)

        return {"success": True, "id": shader_id, "updated": updated}
    except HTTPException:
        raise
    except Exception as e:
        _log_event("update_shader_metadata_failed", level="error", shader_id=shader_id, error=str(e))
        raise HTTPException(500, f"Update failed: {str(e)}")

# ========================= COORDINATE SYNC =========================

@router.post("/api/admin/sync-coordinates")
async def sync_shader_coordinates(payload: CoordinateSyncPayload):
    """Sync coordinates from shader_coordinates.json."""
    try:
        index = await core.asset_service.read_index("shader")
        updated = 0
        skipped = 0

        for entry in index:
            shader_id = entry.get("id")
            if shader_id in payload.coordinates:
                existing_coord = entry.get("coordinate")
                new_coord = payload.coordinates[shader_id]
                if existing_coord is None or payload.overwrite:
                    entry["coordinate"] = new_coord
                    updated += 1
                else:
                    skipped += 1

        if updated > 0:
            await core.asset_service.write_index("shader", index)
            _log_event("sync_shader_coordinates", updated=updated, skipped=skipped)

        return {
            "success": True,
            "updated": updated,
            "skipped": skipped,
            "total": len(index)
        }
    except Exception as e:
        _log_event("sync_shader_coordinates_failed", level="error", error=str(e))
        raise HTTPException(500, f"Sync failed: {str(e)}")
