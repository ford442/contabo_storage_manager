"""FLAC player song library: listing, stats, metadata edits and audio streaming."""

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from ..config import settings
from .song_store import SongMetadata, SongPatch, SongStats, _load_songs, _save_songs

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/songs", response_model=List[SongMetadata])
async def list_songs(
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    rating_gte: Optional[int] = Query(None, ge=0, le=10),
    rating_lt: Optional[int] = Query(None, ge=0, le=10),
    tags: Optional[str] = Query(None),
    untagged: bool = Query(False),
    search: Optional[str] = Query(None),
    sort_by: str = Query("date"),
    sort_desc: bool = Query(True),
    exclude_id: Optional[str] = Query(None),
    type: Optional[str] = Query(None, description="Filter by entry type (e.g. 'video', 'mod')"),
):
    """List all songs with filtering and sorting (flac_player compatible).

    Default (no type) is the FLAC/MP3 catalog from songs.json.
    Pass ``type=mod`` to list tracker modules from the mods index (mod-player).
    """
    # Tracker modules live in mods/index.json — not songs.json
    if type is not None and type.lower() in ("mod", "tracker", "module"):
        from ..mod_router import mods_as_song_metadata
        songs = mods_as_song_metadata()
    else:
        songs = _load_songs()

    # Apply filters
    if type is not None and type.lower() not in ("mod", "tracker", "module"):
        # "song" and null/None are equivalent — songs predate the type field.
        # Only "video" and other explicit types are stored as non-null.
        if type in ("song", "audio"):
            songs = [s for s in songs if s.get("type") in (None, "song", "audio")]
        else:
            songs = [s for s in songs if s.get("type") == type]
    if rating_gte is not None:
        songs = [s for s in songs if (s.get("rating") or 0) >= rating_gte]
    if rating_lt is not None:
        songs = [s for s in songs if (s.get("rating") or 0) < rating_lt]
    if tags:
        tag_list = [t.strip() for t in tags.split(",")]
        songs = [s for s in songs if any(t in s.get("tags", []) for t in tag_list)]
    if untagged:
        songs = [s for s in songs if not s.get("tags")]
    if search:
        search_lower = search.lower()
        songs = [s for s in songs if (
            search_lower in (s.get("name") or "").lower() or
            search_lower in (s.get("title") or "").lower() or
            search_lower in (s.get("author") or "").lower() or
            search_lower in (s.get("artist") or "").lower() or
            search_lower in (s.get("description") or "").lower() or
            any(search_lower in str(tag).lower() for tag in s.get("tags", []))
        )]
    if exclude_id:
        songs = [s for s in songs if s.get("id") != exclude_id]
    
    # Sort
    reverse = sort_desc
    if sort_by == "rating":
        songs.sort(key=lambda s: s.get("rating", 0) or 0, reverse=reverse)
    elif sort_by == "name":
        songs.sort(key=lambda s: s.get("name", "").lower(), reverse=reverse)
    elif sort_by == "play_count":
        songs.sort(key=lambda s: s.get("play_count", 0), reverse=reverse)
    elif sort_by == "last_played":
        songs.sort(key=lambda s: s.get("last_played", ""), reverse=reverse)
    elif sort_by == "random":
        import random
        random.shuffle(songs)
    else:  # date
        songs.sort(key=lambda s: s.get("created_at", s.get("date", "")), reverse=reverse)
    
    # Resolve audio URLs: filename is authoritative for local static serving.
    # Any song with a filename gets a direct static URL regardless of what's
    # stored in the url field (handles old backends, HF Space URLs, etc.).
    # Songs without a filename fall back to the /api/music/{id} proxy endpoint.
    # Skip rewrite for tracker modules — mod_router already set correct URLs.
    base_url = str(settings.static_base_url).rstrip("/")
    api_base = str(settings.static_base_url).split("/files")[0]  # e.g. https://storage.noahcohn.com
    for song in songs:
        if song.get("type") == "mod":
            continue
        filename = song.get("filename")
        url = song.get("url")
        if filename:
            song["url"] = f"{base_url}/audio/music/{filename}"
        elif url and url.startswith("/"):
            song["url"] = f"{api_base}{url}"
        elif not url:
            song["url"] = f"{api_base}/api/music/{song['id']}"
    
    # Apply pagination
    songs = songs[offset:offset + limit]
    
    return songs


@router.get("/songs/stats", response_model=SongStats)
async def get_songs_stats():
    """Get library statistics for flac_player."""
    songs = _load_songs()
    
    if not songs:
        return SongStats()
    
    # Calculate stats
    total_duration = sum(s.get("duration", 0) or 0 for s in songs)
    total_play_count = sum(s.get("play_count", 0) or 0 for s in songs)
    
    # Count unique tags
    all_tags = {}
    untagged = 0
    for song in songs:
        song_tags = song.get("tags", [])
        if not song_tags:
            untagged += 1
        for tag in song_tags:
            all_tags[tag] = all_tags.get(tag, 0) + 1
    
    top_tags = [{"name": k, "count": v} for k, v in sorted(all_tags.items(), key=lambda x: -x[1])[:20]]
    
    return SongStats(
        total_tracks=len(songs),
        rated_4plus=sum(1 for s in songs if (s.get("rating") or 0) >= 4),
        total_duration_hours=total_duration // 3600,
        total_play_count=total_play_count,
        untagged_count=untagged,
        trash_count=0,
        unique_tags=len(all_tags),
        top_tags=top_tags
    )


@router.get("/songs/tags")
async def get_songs_tags():
    """Get all tags with counts for flac_player."""
    songs = _load_songs()
    
    tag_counts = {}
    for song in songs:
        for tag in song.get("tags", []):
            tag_counts[tag] = tag_counts.get(tag, 0) + 1
    
    tags = [{"name": k, "count": v} for k, v in sorted(tag_counts.items(), key=lambda x: -x[1])]
    return {"tags": tags}


@router.get("/songs/debug")
async def debug_songs():
    """Diagnose song URL resolution and file existence. Useful after storage migrations."""
    songs = _load_songs()
    base = Path(settings.files_dir)
    audio_dir = base / "audio" / "music"
    base_url = str(settings.static_base_url).rstrip("/")
    api_base = base_url.split("/files")[0]

    rows = []
    for song in songs[:100]:
        filename = song.get("filename")
        stored_url = song.get("url")
        if filename:
            resolved_url = f"{base_url}/audio/music/{filename}"
            file_exists = (audio_dir / filename).exists()
        elif stored_url:
            resolved_url = stored_url if stored_url.startswith("http") else f"{api_base}{stored_url}"
            file_exists = None  # can't check remote URLs
        else:
            resolved_url = f"{api_base}/api/music/{song['id']}"
            file_exists = any(
                (audio_dir / f"{song['id']}{ext}").exists()
                for ext in [".flac", ".mp3", ".wav", ".ogg", ".m4a"]
            )
        rows.append({
            "id": song.get("id"),
            "name": song.get("title") or song.get("name"),
            "filename": filename,
            "stored_url": stored_url,
            "resolved_url": resolved_url,
            "file_exists": file_exists,
        })

    files_found = sum(1 for r in rows if r["file_exists"] is True)
    files_missing = sum(1 for r in rows if r["file_exists"] is False)
    return {
        "audio_dir": str(audio_dir),
        "static_base_url": base_url,
        "total_songs": len(songs),
        "checked": len(rows),
        "files_found": files_found,
        "files_missing": files_missing,
        "songs": rows,
    }


@router.get("/songs/{song_id}", response_model=SongMetadata)
async def get_song(song_id: str):
    """Get a single song by ID."""
    songs = _load_songs()
    song = next((s for s in songs if s.get("id") == song_id), None)
    if not song:
        raise HTTPException(status_code=404, detail="Song not found")
    
    # Add URL if missing
    if not song.get("url") and song.get("filename"):
        base_url = str(settings.static_base_url).rstrip("/")
        song["url"] = f"{base_url}/audio/music/{song['filename']}"
    
    return song


@router.post("/songs/{song_id}/play")
async def record_song_play(song_id: str):
    """Record that a song was played."""
    songs = _load_songs()
    song = next((s for s in songs if s.get("id") == song_id), None)
    if not song:
        raise HTTPException(status_code=404, detail="Song not found")
    
    song["play_count"] = (song.get("play_count", 0) or 0) + 1
    song["last_played"] = datetime.now(timezone.utc).isoformat()
    
    _save_songs(songs)
    return {"success": True, "play_count": song["play_count"]}


@router.patch("/songs/{song_id}")
async def patch_song(song_id: str, patch: SongPatch):
    """Partially update song metadata."""
    songs = _load_songs()
    song = next((s for s in songs if s.get("id") == song_id), None)
    if not song:
        raise HTTPException(status_code=404, detail="Song not found")
    
    # Apply updates
    updates = patch.model_dump(exclude_unset=True)
    for field, value in updates.items():
        if value is not None:
            song[field] = value
    
    _save_songs(songs)
    return {"success": True, "song": song}


@router.post("/songs/{song_id}/trash")
async def trash_song(song_id: str):
    """Mark a song as trashed."""
    songs = _load_songs()
    song = next((s for s in songs if s.get("id") == song_id), None)
    if not song:
        raise HTTPException(status_code=404, detail="Song not found")
    
    song["trashed"] = True
    song["trashed_at"] = datetime.now(timezone.utc).isoformat()
    
    _save_songs(songs)
    return {"success": True}


@router.delete("/songs/{song_id}")
async def delete_song(song_id: str):
    """Permanently delete a song and its audio file."""
    songs = _load_songs()
    song = next((s for s in songs if s.get("id") == song_id), None)
    if not song:
        raise HTTPException(status_code=404, detail="Song not found")
    
    # Remove from index
    songs = [s for s in songs if s.get("id") != song_id]
    _save_songs(songs)
    
    # Try to delete the audio file if it exists locally
    filename = song.get("filename")
    if filename:
        base = Path(settings.files_dir)
        audio_path = base / "audio" / "music" / filename
        try:
            if audio_path.exists():
                audio_path.unlink()
        except OSError as exc:
            logger.warning("Failed to delete audio file %s: %s", audio_path, exc)
    
    return {"success": True, "deleted": song_id}


@router.get("/music/{song_id}")
async def stream_music_file(song_id: str):
    """Stream a music file by song ID.

    Resolution order:
    1. songs.json index → use the stored filename directly (fast path)
    2. Exact match: {song_id}.{ext} on disk
    3. Prefix match: {song_id}_*.{ext} (upload naming convention)
    4. Substring match: *{song_id}*.{ext} (last resort)

    Falls through all disk checks even when the song is absent from songs.json,
    so files that exist on disk but haven't been re-indexed are still served.
    """
    audio_dir = Path(settings.files_dir) / "audio" / "music"

    _EXT_MIME: dict[str, str] = {
        ".flac": "audio/flac",
        ".wav": "audio/wav",
        ".ogg": "audio/ogg",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".aac": "audio/aac",
    }
    _EXTS = list(_EXT_MIME)

    def _serve(path: Path) -> FileResponse:
        return FileResponse(
            path,
            media_type=_EXT_MIME.get(path.suffix.lower(), "audio/mpeg"),
            headers={"Accept-Ranges": "bytes"},
        )

    # 1. Check the index for a stored filename (avoids a glob on every request).
    songs = _load_songs()
    song = next((s for s in songs if s.get("id") == song_id), None)
    if song:
        filename = song.get("filename")
        if filename:
            file_path = audio_dir / filename
            if file_path.exists():
                return _serve(file_path)

    # 2. Exact match: {song_id}.{ext}
    for ext in _EXTS:
        p = audio_dir / f"{song_id}{ext}"
        if p.exists():
            return _serve(p)

    # 3. Prefix match: {song_id}_*.{ext}  (upload convention: {id}_{title}.flac)
    for ext in _EXTS:
        matches = list(audio_dir.glob(f"{song_id}_*{ext}"))
        if matches:
            return _serve(matches[0])

    # 4. Substring match anywhere in filename
    for ext in _EXTS:
        matches = list(audio_dir.glob(f"*{song_id}*{ext}"))
        if matches:
            return _serve(matches[0])

    raise HTTPException(status_code=404, detail="Audio file not found")


@router.get("/songs/{song_id}/suggest-tags")
async def suggest_song_tags(song_id: str):
    """Suggest tags for a song based on its metadata (simple implementation)."""
    songs = _load_songs()
    song = next((s for s in songs if s.get("id") == song_id), None)
    if not song:
        raise HTTPException(status_code=404, detail="Song not found")
    
    # Simple suggestion logic based on genre and existing tags
    suggestions = []
    
    if song.get("genre"):
        suggestions.append(song["genre"].lower())
    
    # Common music tags based on name/title
    name = (song.get("name") or song.get("title") or "").lower()
    if any(word in name for word in ["electronic", "synth", "techno", "edm"]):
        suggestions.extend(["electronic", "synth"])
    if any(word in name for word in ["rock", "guitar", "band"]):
        suggestions.extend(["rock", "guitar"])
    if any(word in name for word in ["ambient", "chill", "relax", "sleep"]):
        suggestions.extend(["ambient", "chill"])
    if any(word in name for word in ["upbeat", "fast", "dance", "party"]):
        suggestions.extend(["upbeat", "dance"])
    
    # Remove duplicates and already existing tags
    existing = set(t.lower() for t in song.get("tags", []))
    suggestions = [s for s in suggestions if s not in existing]
    
    return {"suggestions": list(set(suggestions)), "source": "auto"}
