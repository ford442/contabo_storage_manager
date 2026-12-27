"""Song models and songs.json persistence.

Shared by the song, upload, video and share endpoints, the FLAC webhook and the
file watcher.
"""

import json
import logging
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel, Field

from ..config import settings

logger = logging.getLogger(__name__)


class SongMetadata(BaseModel):
    """Song metadata model matching flac_player expectations.

    Extra fields (download_url, fileName, artist, …) are allowed so
    ``/api/songs?type=mod`` can pass through mod_router aliases used by
    the tracker player. Without extra=allow FastAPI strips those keys.
    """
    id: str
    name: str
    title: Optional[str] = None
    author: Optional[str] = None
    genre: Optional[str] = None
    rating: Optional[int] = Field(None, ge=1, le=10)
    description: Optional[str] = None
    tags: List[str] = []
    duration: Optional[float] = None
    play_count: int = 0
    last_played: Optional[str] = None
    created_at: Optional[str] = None
    url: Optional[str] = None
    size: Optional[int] = None
    filename: Optional[str] = None
    type: Optional[str] = None
    model_config = {"extra": "allow"}


class SongStats(BaseModel):
    total_tracks: int = 0
    rated_4plus: int = 0
    total_duration_hours: int = 0
    total_play_count: int = 0
    untagged_count: int = 0
    trash_count: int = 0
    unique_tags: int = 0
    top_tags: List[dict] = []


class SongPatch(BaseModel):
    """Partial update for song metadata."""
    name: Optional[str] = None
    title: Optional[str] = None
    author: Optional[str] = None
    genre: Optional[str] = None
    rating: Optional[int] = Field(None, ge=1, le=10)
    description: Optional[str] = None
    tags: Optional[List[str]] = None
    last_played: Optional[str] = None
    play_count: Optional[int] = None


def _get_songs_file() -> Path:
    """Get the songs JSON file path."""
    base = Path(settings.files_dir)
    songs_file = base / "songs.json"
    return songs_file


# Per-worker mtime cache for songs.json — avoids re-parsing ~180KB on every request.
_songs_cache: Optional[List[dict]] = None
_songs_cache_mtime: Optional[float] = None


def _load_songs() -> List[dict]:
    """Load songs from JSON file with mtime-based in-memory cache."""
    global _songs_cache, _songs_cache_mtime
    songs_file = _get_songs_file()
    if not songs_file.exists():
        _songs_cache = []
        _songs_cache_mtime = None
        return []
    try:
        mtime = songs_file.stat().st_mtime
    except OSError:
        mtime = None

    if _songs_cache is not None and mtime is not None and mtime == _songs_cache_mtime:
        # Return a shallow copy so callers can mutate filters without poisoning cache
        return list(_songs_cache)

    try:
        with open(songs_file, "r") as f:
            data = json.load(f)
            songs = data.get("songs", []) if isinstance(data, dict) else data
            if not isinstance(songs, list):
                songs = []
            _songs_cache = songs
            _songs_cache_mtime = mtime
            return list(songs)
    except (json.JSONDecodeError, IOError):
        # If JSON is corrupted, try to recover from backup
        backup = songs_file.with_suffix(".json.bak")
        if backup.exists():
            try:
                with open(backup, "r") as f:
                    data = json.load(f)
                logger.warning("Recovered songs.json from backup after corruption")
                songs = data.get("songs", []) if isinstance(data, dict) else data
                if not isinstance(songs, list):
                    songs = []
                _songs_cache = songs
                _songs_cache_mtime = None
                return list(songs)
            except Exception:
                pass
        return []


def _save_songs(songs: List[dict]):
    """Save songs to JSON file atomically to prevent corruption under concurrent access."""
    global _songs_cache, _songs_cache_mtime
    songs_file = _get_songs_file()
    songs_file.parent.mkdir(parents=True, exist_ok=True)
    temp_file = songs_file.with_suffix(".json.tmp")
    backup_file = songs_file.with_suffix(".json.bak")
    try:
        with open(temp_file, "w") as f:
            json.dump({"songs": songs}, f, indent=2)
        # Keep a backup of the previous version
        if songs_file.exists():
            songs_file.replace(backup_file)
        temp_file.replace(songs_file)
        _songs_cache = list(songs)
        try:
            _songs_cache_mtime = songs_file.stat().st_mtime
        except OSError:
            _songs_cache_mtime = None
    except Exception:
        # Clean up temp file on failure
        try:
            temp_file.unlink(missing_ok=True)
        except Exception:
            pass
        raise
