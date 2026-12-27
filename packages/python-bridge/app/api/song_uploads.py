"""Adding songs to the library: directory scan and audio file upload."""

import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydub import AudioSegment
from pydub.exceptions import CouldntDecodeError

from ..config import settings
from ..ftp_client import ftp_client
from .song_store import _load_songs, _save_songs

logger = logging.getLogger(__name__)
router = APIRouter()


def normalize_audio_to_flac(audio: AudioSegment, dest: Path) -> AudioSegment:
    """Normalize audio to 16-bit / 44.1kHz / stereo FLAC and export.

    This matches the format of the reference files at noahcohn.com/songs.
    """
    audio = audio.set_frame_rate(44100)
    audio = audio.set_channels(2)
    audio = audio.set_sample_width(3)  # 24-bit (stored as s32)
    audio.export(dest, format="flac", parameters=["-compression_level", "8"])
    return audio


@router.post("/songs/scan")
async def scan_songs():
    """Scan the audio/music directory and add any unindexed files to songs.json.

    Safe to call repeatedly — existing entries are never overwritten.
    Returns a list of newly added filenames.
    """
    audio_dir = Path(settings.files_dir) / "audio" / "music"
    if not audio_dir.exists():
        return {"added": [], "message": "Audio directory does not exist"}

    songs = _load_songs()
    indexed = {s.get("filename") for s in songs if s.get("filename")}

    audio_exts = {".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac"}
    base_url = str(settings.static_base_url).rstrip("/")
    added = []

    for path in sorted(audio_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() not in audio_exts:
            continue
        if path.name in indexed:
            continue

        import re as _re
        m = _re.match(r"^([0-9a-f]{8})_(.+)\.[^.]+$", path.name, _re.IGNORECASE)
        if m:
            song_id = m.group(1)
            raw_title = m.group(2).replace("_", " ")
        else:
            song_id = str(uuid.uuid4())[:8]
            raw_title = path.stem.replace("_", " ")

        songs.append({
            "id":          song_id,
            "name":        path.name,
            "title":       raw_title.strip() or "Untitled",
            "author":      "Noah Cohn",
            "genre":       None,
            "rating":      None,
            "description": f"Auto-indexed on {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
            "tags":        [],
            "duration":    None,
            "play_count":  0,
            "last_played": None,
            "created_at":  datetime.now(timezone.utc).isoformat(),
            "filename":    path.name,
            "url":         f"{base_url}/audio/music/{path.name}",
            "size":        path.stat().st_size,
            "type":        None,
        })
        added.append(path.name)

    if added:
        _save_songs(songs)
        logger.info("scan_songs: indexed %d new file(s)", len(added))

    return {"added": added, "total_indexed": len(songs)}


@router.post("/songs/upload")
async def upload_song(
    file: UploadFile = File(...),
    title: str = Form(...),
    author: str = Form("Unknown"),
    genre: str = Form(""),
    description: str = Form(""),
    tags: str = Form(""),
):
    """Upload a music file (MP3, FLAC, WAV, OGG) and add it to the songs library.

    This endpoint always converts uploaded audio to high-quality FLAC using
    pydub/ffmpeg and stores the result under audio/music/. It then indexes
    the song in songs.json and notifies the external FLAC player backend if configured.
    """
    # Validate file extension
    filename = file.filename or ""
    ext = Path(filename).suffix.lower()
    allowed_exts = ['.mp3', '.flac', '.wav', '.ogg', '.m4a', '.aac']

    if ext not in allowed_exts:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file type. Allowed: {', '.join(allowed_exts)}"
        )

    # Generate unique ID and target filename (always .flac)
    song_id = str(uuid.uuid4())[:8]
    safe_title = "".join(c for c in title if c.isalnum() or c in (' ', '-', '_')).strip()
    safe_title = safe_title.replace(' ', '_') or "untitled"
    storage_filename = f"{song_id}_{safe_title}.flac"

    # Prepare directories
    base = Path(settings.files_dir)
    music_dir = base / "audio" / "music"
    music_dir.mkdir(parents=True, exist_ok=True)

    # Read uploaded content to temp file first
    temp_path = Path("/tmp") / f"{uuid.uuid4()}_{filename}"
    content = await file.read()
    max_bytes = settings.max_upload_mb * 1024 * 1024
    if len(content) > max_bytes:
        raise HTTPException(status_code=413, detail=f"File exceeds {settings.max_upload_mb} MB limit")
    temp_path.write_bytes(content)

    try:
        try:
            audio = AudioSegment.from_file(str(temp_path))
        except (CouldntDecodeError, FileNotFoundError):
            raise HTTPException(status_code=400, detail="Could not decode file. Is ffmpeg installed on the server?")

        # Export to standard FLAC (16-bit / 44.1kHz / stereo)
        dest = music_dir / storage_filename
        audio = normalize_audio_to_flac(audio, dest)
        duration_sec = len(audio) / 1000.0
        size_bytes = dest.stat().st_size if dest.exists() else len(content)
    finally:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except Exception:
            pass

    # Mirror to external SFTP (best-effort)
    remote_rel = f"{settings.external_flac_dir}/{storage_filename}"
    try:
        await ftp_client.upload(dest, remote_rel)
    except Exception as exc:
        logger.warning("Failed to mirror FLAC to external storage: %s", exc)

    # Parse tags
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]

    # Create song entry
    # Use the direct nginx static URL so the browser can stream the file
    # directly without proxying through FastAPI.
    base_url = str(settings.static_base_url).rstrip("/")
    direct_url = f"{base_url}/audio/music/{storage_filename}"
    song = {
        "id": song_id,
        "name": f"{title}.flac",
        "title": title,
        "author": author,
        "genre": genre or None,
        "rating": None,
        "description": description or f"Uploaded on {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
        "tags": tag_list,
        "duration": round(duration_sec, 2),
        "play_count": 0,
        "last_played": None,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "filename": storage_filename,
        "url": direct_url,
        "size": size_bytes,
    }

    # Add to songs index (idempotent: skip if already indexed by filename)
    songs = _load_songs()
    if not any(s.get("filename") == storage_filename for s in songs):
        songs.append(song)
        _save_songs(songs)
    else:
        logger.info("Song %s already in index, skipping duplicate append", storage_filename)

    # Song metadata is written directly to local songs.json;
    # the static React flac_player app reads from /api/songs.

    return {
        "success": True,
        "song": song,
        "message": f"Uploaded {filename} successfully"
    }
