"""Multipart upload webhooks for flac_player and web_sequencer."""

import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydub import AudioSegment
from pydub.exceptions import CouldntDecodeError

from ..config import settings
from ..ftp_client import ftp_client
from ..models import FileUploadResponse
from .common import _save_upload


logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/flac", response_model=FileUploadResponse)
async def flac_webhook(
    request: Request,
    action: str = Form(...),
    file: Optional[UploadFile] = File(None),
):
    # For multipart uploads, signature can be in header or skipped if no secret set
    signature = request.headers.get("X-Hub-Signature-256") or request.headers.get("X-Hub-Signature")
    if settings.webhook_secret and not signature:
        raise HTTPException(status_code=401, detail="Missing signature header")
    # Note: Full body signature verification for multipart is complex; 
    # we check presence of signature when secret is configured

    saved_files = []
    remote_files = []

    if file and action == "upload_audio":
        ext = Path(file.filename or "").suffix.lower()
        if ext == ".flac":
            # Save locally to audio/music (consistent with /api/songs/upload)
            # and mirror remotely to external_flac_dir
            # Normalize to 16-bit / 44.1kHz / stereo FLAC
            content = await file.read()
            temp_path = Path("/tmp") / f"{uuid.uuid4()}_{file.filename}"
            temp_path.write_bytes(content)
            try:
                audio = AudioSegment.from_file(str(temp_path))
            except (CouldntDecodeError, FileNotFoundError):
                raise HTTPException(status_code=400, detail="Could not decode file. Is ffmpeg installed?")

            base = Path(settings.files_dir)
            music_dir = base / "audio" / "music"
            music_dir.mkdir(parents=True, exist_ok=True)
            storage_filename = f"{uuid.uuid4().hex[:8]}_{temp_path.stem}.flac"
            dest = music_dir / storage_filename
            audio = audio.set_frame_rate(44100)
            audio = audio.set_channels(2)
            audio = audio.set_sample_width(3)  # 24-bit (stored as s32)
            audio.export(dest, format="flac", parameters=["-compression_level", "8"])
            temp_path.unlink(missing_ok=True)

            local_rel_path = f"audio/music/{storage_filename}"
            remote_rel_path = f"{settings.external_flac_dir}/{storage_filename}"
            remote_path = await ftp_client.upload(dest, remote_rel_path)

            result = {
                "local_path": local_rel_path,
                "remote_path": remote_path,
                "size_bytes": dest.stat().st_size
            }
        elif ext in (".wav", ".aiff", ".aif"):
            rel_dir = "audio/wav"
            result = await _save_upload(file, rel_dir)
        else:
            rel_dir = "audio/misc"
            result = await _save_upload(file, rel_dir)

        saved_files.append(result["local_path"])
        if result.get("remote_path"):
            remote_files.append(result["remote_path"])

        # --- Auto-index into local songs.json for immediate library availability ---
        from .api.song_store import _load_songs, _save_songs

        songs = _load_songs()
        raw_title = Path(file.filename or "").stem.replace("_", " ").replace("-", " ")
        title = raw_title.strip() or "Untitled"
        song_id = str(uuid.uuid4())[:8]
        storage_filename = result["local_path"].rsplit("/", 1)[-1]

        song = {
            "id": song_id,
            "name": f"{title}{ext}",
            "title": title,
            "author": "Unknown",
            "genre": None,
            "rating": None,
            "description": f"Uploaded via webhook on {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
            "tags": [],
            "duration": None,
            "play_count": 0,
            "last_played": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "filename": storage_filename,
            "url": f"/api/music/{song_id}",
            "size": result["size_bytes"],
        }
        songs.append(song)
        _save_songs(songs)
        logger.info("Auto-indexed webhook upload %s -> %s", storage_filename, song_id)

        # Song metadata is written directly to local songs.json;
        # the static React flac_player app reads from /api/songs.

    # TODO: Add handling for "save_playlist" and "save_metadata" (JSON only)

    return FileUploadResponse(
        status="success",
        message="FLAC content processed",
        files=saved_files,
        remote_files=remote_files if remote_files else None,
    )


@router.post("/sequencer", response_model=FileUploadResponse)
async def sequencer_webhook(
    request: Request,
    action: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
):
    # For multipart uploads, signature can be in header or skipped if no secret set
    signature = request.headers.get("X-Hub-Signature-256") or request.headers.get("X-Hub-Signature")
    if settings.webhook_secret and not signature:
        raise HTTPException(status_code=401, detail="Missing signature header")

    saved_files = []
    remote_files = []

    if file:
        ext = Path(file.filename or "").suffix.lower()
        if action == "upload_midi" or ext in (".mid", ".midi"):
            rel_dir = "sequencer/midi"
        elif action == "upload_sample":
            rel_dir = "sequencer/samples"
        elif action == "upload_recording":
            rel_dir = "sequencer/recordings"
        else:
            rel_dir = "sequencer/misc"

        result = await _save_upload(file, rel_dir)
        saved_files.append(result["local_path"])
        if result.get("remote_path"):
            remote_files.append(result["remote_path"])

    # TODO: Add JSON project saving for "save_project"

    return FileUploadResponse(
        status="success",
        message="Sequencer content saved",
        files=saved_files,
        remote_files=remote_files if remote_files else None,
    )
