"""Admin operations: rebuild indexes from the bucket, seed data, list folders."""

import json
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from . import core
from .config import STORAGE_MAP
from .core import _log_event, cache_clear, cache_delete, run_io

router = APIRouter()


# ========================= ADMIN SYNC =========================

@router.post("/api/admin/sync-music")
async def sync_music_folder(type: Optional[str] = Query(None, alias="type")):
    """Scans the music/ folder and rebuilds the music index.

    Optional ?type=music only allows targeting the music type explicitly.
    """
    if type is not None and type != "music":
        raise HTTPException(400, "sync-music only supports type=music")

    config = STORAGE_MAP["music"]
    report = {"added": 0, "removed": 0}

    try:
        blobs = await run_io(lambda: list(core.bucket.list_blobs(prefix=config["folder"])))

        audio_files = []
        for b in blobs:
            fname = b.name.replace(config["folder"], "")
            if fname and not b.name.endswith(config["index"]):
                lower = fname.lower()
                if lower.endswith((".flac", ".wav", ".mp3", ".ogg")):
                    audio_files.append({
                        "filename": fname,
                        "name": fname,
                        "size": b.size,
                        "url": b.public_url
                    })

        index_data = await core.asset_service.read_index("music")
        if not isinstance(index_data, list):
            index_data = []

        index_map = {item["filename"]: item for item in index_data}
        disk_set = set(f["filename"] for f in audio_files)

        new_index = [item for item in index_data if item["filename"] in disk_set]
        report["removed"] = len(index_data) - len(new_index)

        for file_info in audio_files:
            if file_info["filename"] not in index_map:
                new_entry = {
                    "id": str(uuid.uuid4()),
                    "filename": file_info["filename"],
                    "name": file_info["name"],
                    "type": "music",
                    "date": datetime.now().strftime("%Y-%m-%d"),
                    "author": "Unknown",
                    "description": "",
                    "rating": None,
                    "genre": None,
                    "last_played": None,
                    "url": file_info["url"],
                    "size": file_info["size"],
                    "updated_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
                }
                new_index.insert(0, new_entry)
                report["added"] += 1

        for item in new_index:
            if "updated_at" not in item:
                item["updated_at"] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

        if report["added"] > 0 or report["removed"] > 0:
            await core.asset_service.write_index("music", new_index)

        await cache_delete("library:music")
        await cache_delete("library:all")

        report["total"] = len(new_index)
        _log_event("sync_music_folder", type=type, report=report)
        return report
    except Exception as e:
        raise HTTPException(500, f"Failed to sync music: {str(e)}")


# ========================= ADMIN / SYNC =========================

@router.post("/api/admin/sync-images")
async def sync_images_folder():
    config = STORAGE_MAP["image"]
    report = {"added": 0, "removed": 0}

    try:
        blobs = await run_io(lambda: list(core.bucket.list_blobs(prefix=config["folder"])))
        media_files = []
        for b in blobs:
            fname = b.name.replace(config["folder"], "")
            if fname and not b.name.endswith(config["index"]):
                lower = fname.lower()
                if lower.endswith(('.png', '.jpg', '.jpeg', '.webp', '.gif')):
                    media_files.append({
                        "filename": fname,
                        "name": fname,
                        "size": b.size,
                        "url": b.public_url
                    })

        index_data = await core.asset_service.read_index("image")
        index_map = {item["filename"]: item for item in index_data}
        disk_set = set(f["filename"] for f in media_files)

        new_index = [item for item in index_data if item["filename"] in disk_set]
        report["removed"] = len(index_data) - len(new_index)

        now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        for file_info in media_files:
            if file_info["filename"] not in index_map:
                new_index.insert(0, {
                    "id": str(uuid.uuid4()),
                    "filename": file_info["filename"],
                    "name": file_info["name"],
                    "type": "image",
                    "date": datetime.now().strftime("%Y-%m-%d"),
                    "author": "Unknown",
                    "description": "",
                    "rating": None,
                    "url": file_info["url"],
                    "size": file_info["size"],
                    "updated_at": now,
                })
                report["added"] += 1

        if report["added"] > 0 or report["removed"] > 0:
            await core.asset_service.write_index("image", new_index)

        report["total"] = len(new_index)
        return report
    except Exception as e:
        raise HTTPException(500, f"Failed to sync images: {str(e)}")

@router.post("/api/admin/sync-videos")
async def sync_videos_folder():
    config = STORAGE_MAP["video"]
    report = {"added": 0, "removed": 0}

    try:
        blobs = await run_io(lambda: list(core.bucket.list_blobs(prefix=config["folder"])))
        media_files = []
        for b in blobs:
            fname = b.name.replace(config["folder"], "")
            if fname and not b.name.endswith(config["index"]):
                lower = fname.lower()
                if lower.endswith(('.mp4', '.webm', '.mov')):
                    media_files.append({
                        "filename": fname,
                        "name": fname,
                        "size": b.size,
                        "url": b.public_url
                    })

        index_data = await core.asset_service.read_index("video")
        index_map = {item["filename"]: item for item in index_data}
        disk_set = set(f["filename"] for f in media_files)

        new_index = [item for item in index_data if item["filename"] in disk_set]
        report["removed"] = len(index_data) - len(new_index)

        now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        for file_info in media_files:
            if file_info["filename"] not in index_map:
                new_index.insert(0, {
                    "id": str(uuid.uuid4()),
                    "filename": file_info["filename"],
                    "name": file_info["name"],
                    "type": "video",
                    "date": datetime.now().strftime("%Y-%m-%d"),
                    "author": "Unknown",
                    "description": "",
                    "rating": None,
                    "url": file_info["url"],
                    "size": file_info["size"],
                    "updated_at": now,
                })
                report["added"] += 1

        if report["added"] > 0 or report["removed"] > 0:
            await core.asset_service.write_index("video", new_index)

        report["total"] = len(new_index)
        return report
    except Exception as e:
        raise HTTPException(500, f"Failed to sync videos: {str(e)}")

@router.post("/api/admin/sync")
async def sync_gcs_storage(type: Optional[str] = Query(None, alias="type")):
    """Sync one or more GCS asset folders back into index files.

    When no ?type= parameter is provided, all asset types except default and
    music are synchronized. Passing ?type=shader or ?type=music will target a
    single type explicitly.
    """
    requested_types = [t.strip() for t in type.split(",")] if type else []
    if requested_types:
        invalid = [t for t in requested_types if t not in STORAGE_MAP or t == "default"]
        if invalid:
            raise HTTPException(400, f"Unsupported sync type(s): {', '.join(invalid)}")
        sync_types = requested_types
    else:
        sync_types = [t for t in STORAGE_MAP if t != "default" and t != "music"]

    report = {}

    for item_type in sync_types:
        config = STORAGE_MAP[item_type]
        added = 0
        removed = 0

        try:
            blobs = await run_io(lambda: list(core.bucket.list_blobs(prefix=config["folder"])))
            actual_files = []

            for b in blobs:
                fname = b.name.replace(config["folder"], "")
                if not fname or b.name.endswith(config["index"]):
                    continue
                if item_type == "shader":
                    if "/" in fname:
                        continue
                    if fname.lower().endswith(".wgsl"):
                        actual_files.append(fname)
                else:
                    actual_files.append(fname)

            index_data = await core.asset_service.read_index(item_type)
            if not isinstance(index_data, list):
                index_data = []

            index_map = {item["filename"]: item for item in index_data}
            disk_set = set(actual_files)

            new_index = [item for item in index_data if item["filename"] in disk_set]
            removed = len(index_data) - len(new_index)
            for item in new_index:
                if "updated_at" not in item:
                    item["updated_at"] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

            for filename in actual_files:
                if filename not in index_map:
                    if item_type == "shader":
                        shader_id = filename.replace(".wgsl", "")
                        new_entry = {
                            "id": shader_id,
                            "filename": filename,
                            "type": "shader",
                            "date": datetime.now().strftime("%Y-%m-%d"),
                            "name": shader_id.replace("-", " ").title(),
                            "author": "Unknown",
                            "description": "Auto-discovered",
                            "genre": None,
                            "last_played": None,
                            "stars": 0.0,
                            "rating_count": 0,
                            "play_count": 0,
                            "updated_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "thumbnail": None
                        }
                        meta_blob = core.bucket.blob(f"{config['folder']}{shader_id}/metadata.json")
                        if await run_io(meta_blob.exists):
                            try:
                                meta_content = json.loads(await run_io(meta_blob.download_as_text))
                                new_entry.update({
                                    k: v for k, v in meta_content.items()
                                    if k in {
                                        "name", "author", "description", "tags",
                                        "coordinate", "stars", "rating_count",
                                        "play_count", "thumbnail", "updated_at"
                                    }
                                })
                            except Exception:
                                pass
                    else:
                        new_entry = {
                            "id": str(uuid.uuid4()),
                            "filename": filename,
                            "type": item_type,
                            "date": datetime.now().strftime("%Y-%m-%d"),
                            "name": filename,
                            "author": "Unknown",
                            "description": "Auto-discovered",
                            "genre": None,
                            "last_played": None,
                            "updated_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
                        }

                        if filename.endswith(".json") and item_type in ["song", "pattern", "bank"]:
                            try:
                                b = core.bucket.blob(f"{config['folder']}{filename}")
                                content = json.loads(await run_io(b.download_as_text))
                                if "name" in content:
                                    new_entry["name"] = content["name"]
                                if "author" in content:
                                    new_entry["author"] = content["author"]
                            except Exception:
                                pass

                    new_index.insert(0, new_entry)
                    added += 1

            if added > 0 or removed > 0:
                await core.asset_service.write_index(item_type, new_index)

            report[item_type] = {"added": added, "removed": removed, "status": "synced"}
        except Exception as e:
            report[item_type] = {"error": str(e)}

    await cache_clear()
    _log_event("sync_gcs_storage", report=report)
    return report

@router.post("/api/admin/seed-test-samples")
async def seed_test_samples():
    """Creates test sample entries for development."""
    test_samples = [
        {"id": "test-flac-001", "name": "Test Ambient Track.flac", "filename": "test-flac-001.flac",
         "type": "sample", "author": "Test Artist", "date": "2024-02-09", "description": "Test ambient", "rating": 8, "genre": "ambient"},
        {"id": "test-wav-002", "name": "Test Bass Line.wav", "filename": "test-wav-002.wav",
         "type": "sample", "author": "Test Artist", "date": "2024-02-09", "description": "Test bass", "rating": 7, "genre": "bass"},
        {"id": "test-flac-003", "name": "Unrated Demo.flac", "filename": "test-flac-003.flac",
         "type": "sample", "author": "Unknown", "date": "2024-02-09", "description": "Demo", "rating": None, "genre": None}
    ]

    try:
        index_data = await core.asset_service.read_index("sample")
        existing_ids = {item.get("id") for item in index_data}
        added = 0
        for sample in test_samples:
            if sample["id"] not in existing_ids:
                index_data.insert(0, sample)
                added += 1
        if added:
            await core.asset_service.write_index("sample", index_data)
        return {"success": True, "added": added, "total": len(index_data)}
    except Exception as e:
        raise HTTPException(500, f"Failed to seed: {str(e)}")

@router.post("/api/admin/seed-brainfuck-examples")
async def seed_brainfuck_examples():
    examples = [
        {"id": "bf-mandelbrot", "name": "Mandelbrot Set", "type": "brainfuck", "author": "Classic BF",
         "date": "2026-03-07", "description": "bf2wasm + -O3", "filename": "mandelbrot.bf",
         "execution_time_ms": 1247, "cells": 30000, "relative_to_cpp": 0.26, "relative_to_js": 1.48},
        {"id": "bf-fib", "name": "Fibonacci n=40", "type": "brainfuck", "author": "Classic BF",
         "date": "2026-03-07", "description": "fuck compiler", "filename": "fib.bf",
         "execution_time_ms": 47, "cells": 30000, "relative_to_cpp": 0.17, "relative_to_js": 2.1},
        {"id": "bf-sieve", "name": "Prime Sieve n=1M", "type": "brainfuck", "author": "Classic BF",
         "date": "2026-03-07", "description": "brainfuck2wasm", "filename": "sieve.bf",
         "execution_time_ms": 184, "cells": 16384, "relative_to_cpp": 0.22, "relative_to_js": 1.9}
    ]

    try:
        idx = await core.asset_service.read_index("brainfuck")
        existing_ids = {item.get("id") for item in idx}
        added = 0
        for ex in examples:
            if ex["id"] not in existing_ids:
                idx.insert(0, ex)
                added += 1
        if added:
            await core.asset_service.write_index("brainfuck", idx)
        return {"success": True, "added": added, "total": len(idx)}
    except Exception as e:
        raise HTTPException(500, f"Failed to seed: {str(e)}")

# ========================= STORAGE LISTING =========================

@router.get("/api/storage/files")
async def list_gcs_folder(folder: str = Query(..., description="Folder name, e.g., 'songs' or 'samples'")):
    config = STORAGE_MAP.get(folder)
    prefix = config["folder"] if config else f"{folder}/"
    
    try:
        def _fetch_blobs():
            blobs = core.bucket.list_blobs(prefix=prefix, delimiter="/")
            file_list = []
            for blob in blobs:
                name = blob.name.replace(prefix, "")
                if name:
                    file_list.append({
                        "filename": name,
                        "size": blob.size,
                        "updated": blob.updated.isoformat() if blob.updated else None,
                        "url": blob.public_url if blob.public_url else None
                    })
            return file_list
        
        files = await run_io(_fetch_blobs)
        return {"folder": prefix, "count": len(files), "files": files}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
