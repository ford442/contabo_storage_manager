"""Binary assets: samples, music, images and videos."""

import os
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from . import core
from .config import STORAGE_MAP
from .core import _log_event, run_io
from .models import SampleMetaUpdatePayload

router = APIRouter()


# ========================= SAMPLES =========================

@router.post("/api/samples")
async def upload_sample(
    file: UploadFile = File(...),
    author: str = Form(...),
    description: str = Form(""),
    rating: Optional[int] = Form(None)
):
    sample_id = str(uuid.uuid4())
    ext = os.path.splitext(file.filename)[1]
    storage_filename = f"{sample_id}{ext}"
    config = STORAGE_MAP["sample"]
    full_path = f"{config['folder']}{storage_filename}"
    
    now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    meta = {
        "id": sample_id,
        "name": file.filename,
        "author": author,
        "date": datetime.now().strftime("%Y-%m-%d"),
        "type": "sample",
        "description": description,
        "filename": storage_filename,
        "rating": rating,
        "updated_at": now
    }
    
    try:
        blob = core.bucket.blob(full_path)
        await run_io(blob.upload_from_file, file.file, content_type=file.content_type)

        idx = await core.asset_service.read_index("sample")
        idx.insert(0, meta)
        await core.asset_service.write_index("sample", idx)
        _log_event("upload_sample", sample_id=sample_id, filename=storage_filename)
        return {"success": True, "id": sample_id}
    except Exception as e:
        raise HTTPException(500, str(e))

@router.get("/api/samples/{sample_id}")
async def get_sample(sample_id: str):
    config = STORAGE_MAP["sample"]
    idx = await core.asset_service.read_index("sample")
    entry = next((i for i in idx if i["id"] == sample_id), None)
    if not entry:
        raise HTTPException(404, "Sample not found")
    
    blob_path = f"{config['folder']}{entry['filename']}"
    blob = core.bucket.blob(blob_path)
    if not await run_io(blob.exists):
        raise HTTPException(404, "File missing")
    
    def iterfile():
        with blob.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                yield chunk
    
    return StreamingResponse(
        iterfile(),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename={entry['name']}"}
    )

@router.post("/api/samples/{sample_id}/play")
async def record_play(sample_id: str):
    now = datetime.now().isoformat()
    try:
        index_data = await core.asset_service.read_index("sample")
        entry = next((item for item in index_data if item.get("id") == sample_id), None)
        if not entry:
            raise HTTPException(404, "Sample not found")

        entry["last_played"] = now
        await core.asset_service.write_index("sample", index_data)
        return {"success": True, "id": sample_id, "last_played": now}
    except HTTPException:
        raise
    except Exception as e:
        _log_event("record_sample_play_failed", level="error", sample_id=sample_id, error=str(e))
        raise HTTPException(500, f"Failed: {str(e)}")

@router.put("/api/samples/{sample_id}")
async def update_sample_metadata(sample_id: str, payload: SampleMetaUpdatePayload):
    try:
        index_data = await core.asset_service.read_index("sample")
        entry_idx = next((i for i, item in enumerate(index_data) if item.get("id") == sample_id), -1)
        if entry_idx == -1:
            raise HTTPException(404, "Sample not found")

        entry = index_data[entry_idx]
        update_happened = False

        if payload.name is not None and payload.name != entry.get("name"):
            entry["name"] = payload.name
            update_happened = True
        if payload.description is not None:
            entry["description"] = payload.description
            update_happened = True
        if payload.rating is not None:
            entry["rating"] = payload.rating
            update_happened = True
        if payload.genre is not None:
            entry["genre"] = payload.genre
            update_happened = True
        if payload.last_played is not None:
            entry["last_played"] = payload.last_played
            update_happened = True

        if update_happened:
            entry["updated_at"] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
            await core.asset_service.write_index("sample", index_data)
            _log_event("update_sample_metadata", sample_id=sample_id, action="metadata_updated")

        return {"success": True, "id": sample_id, "action": "metadata_updated" if update_happened else "no_change"}
    except HTTPException:
        raise
    except Exception as e:
        _log_event("update_sample_metadata_failed", level="error", sample_id=sample_id, error=str(e))
        raise HTTPException(500, f"Failed: {str(e)}")

# ========================= MUSIC =========================

@router.get("/api/music/{music_id}")
async def get_music_file(music_id: str):
    config = STORAGE_MAP["music"]
    idx = await core.asset_service.read_index("music")
    entry = next((i for i in idx if i["id"] == music_id), None)
    if not entry:
        raise HTTPException(404, "Music not found")
    
    blob_path = f"{config['folder']}{entry['filename']}"
    blob = core.bucket.blob(blob_path)
    if not await run_io(blob.exists):
        raise HTTPException(404, "File missing")
    
    def iterfile():
        with blob.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                yield chunk
    
    lower_name = entry['filename'].lower()
    if lower_name.endswith('.flac'):
        media_type = 'audio/flac'
    elif lower_name.endswith('.wav'):
        media_type = 'audio/wav'
    elif lower_name.endswith('.mp3'):
        media_type = 'audio/mpeg'
    else:
        media_type = 'audio/mpeg'
    
    return StreamingResponse(
        iterfile(),
        media_type=media_type,
        headers={"Content-Disposition": f'inline; filename="{entry["name"]}"'}
    )

@router.put("/api/music/{music_id}")
async def update_music_metadata(music_id: str, payload: SampleMetaUpdatePayload):
    try:
        index_data = await core.asset_service.read_index("music")
        entry_idx = next((i for i, item in enumerate(index_data) if item.get("id") == music_id), -1)
        if entry_idx == -1:
            raise HTTPException(404, "Music not found")

        entry = index_data[entry_idx]
        update_happened = False

        if payload.name is not None:
            entry["name"] = payload.name
            update_happened = True
        if payload.rating is not None:
            entry["rating"] = payload.rating
            update_happened = True
        if payload.genre is not None:
            entry["genre"] = payload.genre
            update_happened = True
        if payload.description is not None:
            entry["description"] = payload.description
            update_happened = True

        if update_happened:
            entry["updated_at"] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
            await core.asset_service.write_index("music", index_data)
            _log_event("update_music_metadata", music_id=music_id, action="updated")

        return {"success": True, "id": music_id, "action": "updated" if update_happened else "no_change"}
    except HTTPException:
        raise
    except Exception as e:
        _log_event("update_music_metadata_failed", level="error", music_id=music_id, error=str(e))
        raise HTTPException(status_code=500, detail=f"Failed to update: {str(e)}")


# ========================= IMAGES =========================

@router.get("/api/images/{image_id}")
async def get_image_file(image_id: str):
    config = STORAGE_MAP["image"]
    idx = await core.asset_service.read_index("image")
    entry = next((i for i in idx if i["id"] == image_id), None)
    if not entry:
        raise HTTPException(404, "Image not found")

    blob_path = f"{config['folder']}{entry['filename']}"
    blob = core.bucket.blob(blob_path)
    if not await run_io(blob.exists):
        raise HTTPException(404, "File missing")

    def iterfile():
        with blob.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                yield chunk

    lower_name = entry['filename'].lower()
    if lower_name.endswith('.png'):
        media_type = 'image/png'
    elif lower_name.endswith(('.jpg', '.jpeg')):
        media_type = 'image/jpeg'
    elif lower_name.endswith('.webp'):
        media_type = 'image/webp'
    elif lower_name.endswith('.gif'):
        media_type = 'image/gif'
    else:
        media_type = 'application/octet-stream'

    return StreamingResponse(
        iterfile(),
        media_type=media_type,
        headers={"Content-Disposition": f'inline; filename="{entry["name"]}"'}
    )

@router.put("/api/images/{image_id}")
async def update_image_metadata(image_id: str, payload: SampleMetaUpdatePayload):
    try:
        index_data = await core.asset_service.read_index("image")
        entry_idx = next((i for i, item in enumerate(index_data) if item.get("id") == image_id), -1)
        if entry_idx == -1:
            raise HTTPException(404, "Image not found")

        entry = index_data[entry_idx]
        update_happened = False

        if payload.name is not None:
            entry["name"] = payload.name
            update_happened = True
        if payload.rating is not None:
            entry["rating"] = payload.rating
            update_happened = True
        if payload.description is not None:
            entry["description"] = payload.description
            update_happened = True

        if update_happened:
            entry["updated_at"] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
            await core.asset_service.write_index("image", index_data)

        return {"success": True, "id": image_id, "action": "updated" if update_happened else "no_change"}
    except HTTPException:
        raise
    except Exception as e:
        _log_event("update_image_failed", level="error", image_id=image_id, error=str(e))
        raise HTTPException(500, f"Failed: {str(e)}")

# ========================= VIDEOS =========================

@router.get("/api/videos/{video_id}")
async def get_video_file(video_id: str):
    config = STORAGE_MAP["video"]
    idx = await core.asset_service.read_index("video")
    entry = next((i for i in idx if i["id"] == video_id), None)
    if not entry:
        raise HTTPException(404, "Video not found")

    blob_path = f"{config['folder']}{entry['filename']}"
    blob = core.bucket.blob(blob_path)
    if not await run_io(blob.exists):
        raise HTTPException(404, "File missing")

    def iterfile():
        with blob.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                yield chunk

    lower_name = entry['filename'].lower()
    if lower_name.endswith('.mp4'):
        media_type = 'video/mp4'
    elif lower_name.endswith('.webm'):
        media_type = 'video/webm'
    elif lower_name.endswith('.mov'):
        media_type = 'video/quicktime'
    else:
        media_type = 'application/octet-stream'

    return StreamingResponse(
        iterfile(),
        media_type=media_type,
        headers={"Content-Disposition": f'inline; filename="{entry["name"]}"'}
    )

@router.put("/api/videos/{video_id}")
async def update_video_metadata(video_id: str, payload: SampleMetaUpdatePayload):
    try:
        index_data = await core.asset_service.read_index("video")
        entry_idx = next((i for i, item in enumerate(index_data) if item.get("id") == video_id), -1)
        if entry_idx == -1:
            raise HTTPException(404, "Video not found")

        entry = index_data[entry_idx]
        update_happened = False

        if payload.name is not None:
            entry["name"] = payload.name
            update_happened = True
        if payload.rating is not None:
            entry["rating"] = payload.rating
            update_happened = True
        if payload.description is not None:
            entry["description"] = payload.description
            update_happened = True

        if update_happened:
            entry["updated_at"] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
            await core.asset_service.write_index("video", index_data)

        return {"success": True, "id": video_id, "action": "updated" if update_happened else "no_change"}
    except HTTPException:
        raise
    except Exception as e:
        _log_event("update_video_failed", level="error", video_id=video_id, error=str(e))
        raise HTTPException(500, f"Failed: {str(e)}")
