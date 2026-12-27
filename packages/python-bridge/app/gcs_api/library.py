"""Generic library items (songs, patterns, banks, ...) under ``/api/songs``."""

import json
import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query

from . import core
from .config import STORAGE_MAP
from .core import _log_event, _write_json_sync, cache_get, cache_set, run_io
from .models import ItemPayload, MetaData, MetaPatch, SortBy

router = APIRouter()


# ========================= SONGS / SAMPLES / MUSIC (Original) =========================

@router.get("/api/songs", response_model=List[MetaData])
async def list_library(
    type: Optional[str] = Query(None),
    genre: Optional[str] = Query(None),
    min_rating: Optional[int] = Query(None, ge=1, le=10),
    sort_by: SortBy = Query(SortBy.date),
    sort_desc: bool = Query(True)
):
    cache_key = f"library:{type or 'all'}:{sort_by}:{sort_desc}:{genre}:{min_rating}"
    cached = await cache_get(cache_key)
    if cached:
        return cached

    search_types = [type] if type else ["song", "pattern", "bank", "sample", "music", "shader", "image", "video"]
    results = []

    def effective_rating(item):
        return item.get("rating") if item.get("rating") is not None else item.get("stars", 0)

    for t in search_types:
        try:
            items = await core.asset_service.read_index(t)
            if isinstance(items, list):
                if t == "shader":
                    for shader in items:
                        shader.setdefault("stars", 0.0)
                        shader.setdefault("rating_count", 0)
                        shader.setdefault("play_count", 0)
                        shader.setdefault("rating", shader.get("stars", 0.0))
                        if shader.get("thumbnail"):
                            shader["thumbnail_url"] = core.bucket.blob(
                                f"{STORAGE_MAP['shader']['folder']}{shader['thumbnail']}"
                            ).public_url
                results.extend(items)
        except Exception as e:
            _log_event("read_index_failed", level="error", type=t, error=str(e))

    if genre:
        results = [r for r in results if r.get("genre") == genre]
    if min_rating is not None:
        results = [r for r in results if effective_rating(r) >= min_rating]

    def sort_key(item):
        if sort_by is SortBy.rating:
            val = effective_rating(item)
        else:
            val = item.get(sort_by.value)
        if val is None:
            return (1, "")
        return (0, val)

    results.sort(key=sort_key, reverse=sort_desc)
    await cache_set(cache_key, results, ttl=30)
    return results

@router.post("/api/songs")
async def upload_item(payload: ItemPayload):
    item_id = str(uuid.uuid4())
    date_str = datetime.now().strftime("%Y-%m-%d")
    now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    item_type = payload.type if payload.type in STORAGE_MAP else "song"
    config = STORAGE_MAP[item_type]
    filename = f"{item_id}.json"
    full_path = f"{config['folder']}{filename}"
    
    meta = {
        "id": item_id,
        "name": payload.name,
        "author": payload.author,
        "date": date_str,
        "type": item_type,
        "description": payload.description,
        "filename": filename,
        "rating": payload.rating,
        "updated_at": now
    }
    
    payload.data["_cloud_meta"] = meta
    try:
        await run_io(_write_json_sync, full_path, payload.data)
        current = await core.asset_service.read_index(item_type)
        current.insert(0, meta)
        await core.asset_service.write_index(item_type, current)
        _log_event("upload_item", item_type=item_type, item_id=item_id, filename=filename)
        return {"success": True, "id": item_id}
    except Exception as e:
        raise HTTPException(500, f"Upload failed: {str(e)}")

@router.put("/api/songs/{item_id}")
async def update_item(item_id: str, payload: ItemPayload):
    item_type = payload.type if payload.type in STORAGE_MAP else "song"
    config = STORAGE_MAP[item_type]
    filename = f"{item_id}.json"
    full_path = f"{config['folder']}{filename}"
    date_str = datetime.now().strftime("%Y-%m-%d")
    now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

    new_meta = {
        "id": item_id,
        "name": payload.name,
        "author": payload.author,
        "date": date_str,
        "type": item_type,
        "description": payload.description,
        "filename": filename,
        "rating": payload.rating,
        "updated_at": now
    }

    payload.data["_cloud_meta"] = new_meta
    try:
        await run_io(_write_json_sync, full_path, payload.data)
        current = await core.asset_service.read_index(item_type)
        existing_index = next((i for i, item in enumerate(current) if item.get("id") == item_id), -1)
        if existing_index != -1:
            current.pop(existing_index)
        current.insert(0, new_meta)
        await core.asset_service.write_index(item_type, current)
        _log_event("update_item", item_type=item_type, item_id=item_id, filename=filename)
        return {"success": True, "id": item_id, "action": "updated"}
    except Exception as e:
        raise HTTPException(500, f"Update failed: {str(e)}")

@router.get("/api/songs/{item_id}/meta")
async def get_item_metadata(item_id: str, type: Optional[str] = Query(None)):
    search_types = [type] if type else ["song", "pattern", "bank", "sample", "music", "shader", "image", "video"]
    for t in search_types:
        try:
            index_data = await core.asset_service.read_index(t)
            if isinstance(index_data, list):
                entry = next((item for item in index_data if item.get("id") == item_id), None)
                if entry:
                    return entry
        except Exception:
            continue
    raise HTTPException(404, "Item not found")

@router.get("/api/songs/{item_id}")
async def get_item(item_id: str, type: Optional[str] = Query(None)):
    search_types = [type] if type else ["song", "pattern", "bank", "sample", "music", "shader", "image", "video"]
    for t in search_types:
        if t == "shader":
            try:
                entry = next(
                    (item for item in await core.asset_service.read_index("shader") if item.get("id") == item_id),
                    None
                )
                if entry:
                    return entry
            except Exception:
                continue

        config = STORAGE_MAP.get(t)
        if not config:
            continue
        filepath = f"{config['folder']}{item_id}.json"
        blob = core.bucket.blob(filepath)
        exists = await run_io(blob.exists)
        if exists:
            data = await run_io(blob.download_as_text)
            return json.loads(data)
    raise HTTPException(404, "Item not found")

@router.patch("/api/songs/{item_id}")
async def patch_song(item_id: str, patch: MetaPatch):
    try:
        index = await core.asset_service.read_index("song")
        entry = next((e for e in index if e.get("id") == item_id), None)
        if not entry:
            raise HTTPException(status_code=404, detail="Song not found")

        changes = patch.model_dump(exclude_unset=True)
        if not changes:
            return {"status": "no-op", "message": "Nothing to update"}

        updated = {}
        for field, value in changes.items():
            if field == "tags":
                entry["tags"] = value if value is not None else []
            else:
                entry[field] = value
            updated[field] = entry[field]
        if "updated_at" not in changes:
            entry["updated_at"] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
            updated["updated_at"] = entry["updated_at"]

        await core.asset_service.write_index("song", index)
        _log_event("patch_song", item_id=item_id, updated=updated)
        return {"status": "success", "item_id": item_id, "updated": updated}
    except Exception as e:
        _log_event("patch_song_failed", level="error", item_id=item_id, error=str(e))
        raise HTTPException(status_code=500, detail=str(e))
