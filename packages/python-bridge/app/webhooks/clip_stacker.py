"""clip-stacker project and media endpoints.

Job endpoints (``/webhook/clip-stacker/jobs``) live in ``app.clip_stacker_jobs``.
"""

import json
import logging
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from ..config import settings
from ..ftp_client import ftp_client


logger = logging.getLogger(__name__)
router = APIRouter()


@router.options("/clip-stacker")
async def clip_stacker_options():
    """Handle OPTIONS preflight for clip-stacker endpoints."""
    return Response(
        status_code=204,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS, HEAD",
            "Access-Control-Allow-Headers": "Content-Type, Authorization",
            "Access-Control-Max-Age": "86400",
        }
    )


@router.post("/clip-stacker", response_model=dict)
async def clip_stacker_save(request: Request):
    """Save a clip-stacker project.
    
    Browser apps like clip_stacker cannot compute HMAC signatures without
    exposing the webhook secret in client-side code. This endpoint is
    intentionally open for direct browser-to-server sync.
    
    Expected JSON body:
    {
        "name": "my-project",
        "payload": {
            "clips": [...],
            "transitions": [...]
        }
    }
    """
    body = await request.body()

    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=422, detail="Invalid JSON")

    # Extract required fields
    project_name = data.get("name")
    if not project_name:
        raise HTTPException(status_code=400, detail="Missing 'name' field")
    
    payload = data.get("payload")
    if payload is None:
        raise HTTPException(status_code=400, detail="Missing 'payload' field")

    # Reject path traversal attempts before sanitization
    if ".." in project_name or "/" in project_name or "\\" in project_name:
        raise HTTPException(status_code=400, detail="Path traversal is not allowed")

    # Sanitize project name (replace special chars with underscores)
    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in project_name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid project name")

    # Ensure project directory exists
    projects_dir = Path(settings.files_dir) / "clip-stacker" / "projects"
    projects_dir.mkdir(parents=True, exist_ok=True)

    # Save project JSON
    project_file = projects_dir / f"{safe_name}.json"
    project_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # Upload to external storage
    rel_path = f"clip-stacker/projects/{safe_name}.json"
    remote_path = None
    try:
        remote_path = await ftp_client.upload(project_file, rel_path)
    except Exception as exc:
        logger.warning("FTP upload failed for clip-stacker project (non-fatal): %s", exc)

    return {
        "status": "success",
        "message": f"Project saved: {safe_name}",
        "name": safe_name,
        "local_path": rel_path,
        "remote_path": remote_path,
    }


@router.get("/clip-stacker", response_model=dict)
async def clip_stacker_load(request: Request, name: str = None):
    """Load a clip-stacker project by name, or list all projects if no name is provided.

    Query parameter:
    - name: Project name (optional). When omitted, returns a list of all saved projects.

    Responses:
    - With name: { "payload": { "clips": [...], "transitions": [...] } }
    - Without name: { "projects": [{ "name": "...", "modified": <timestamp> }, ...] }
    """
    projects_dir = Path(settings.files_dir) / "clip-stacker" / "projects"
    projects_dir.mkdir(parents=True, exist_ok=True)

    if not name:
        # List all projects
        projects = []
        for f in sorted(projects_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                projects.append({
                    "name": data.get("name", f.stem),
                    "modified": f.stat().st_mtime,
                })
            except Exception:
                pass
        return {"projects": projects}

    # Reject path traversal attempts before sanitization
    if ".." in name or "/" in name or "\\" in name:
        raise HTTPException(status_code=400, detail="Path traversal is not allowed")

    # Sanitize project name (replace special chars with underscores)
    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid project name")

    # Load project file
    project_file = projects_dir / f"{safe_name}.json"

    # Ensure the resolved path is within projects_dir (prevent traversal)
    try:
        project_file_resolved = project_file.resolve()
        projects_dir_resolved = projects_dir.resolve()
        if not project_file_resolved.is_relative_to(projects_dir_resolved):
            raise HTTPException(status_code=403, detail="Forbidden")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=403, detail="Forbidden")

    if not project_file.exists():
        raise HTTPException(status_code=404, detail=f"Project '{name}' not found")

    try:
        project_data = json.loads(project_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        logger.error("Failed to load project %s: %s", safe_name, exc)
        raise HTTPException(status_code=500, detail="Failed to load project")

    # Return just the payload as per the spec
    return {"payload": project_data.get("payload", {})}


@router.delete("/clip-stacker", response_model=dict)
async def clip_stacker_delete(request: Request, name: str = None, deleteMedia: bool = False):
    """Delete a clip-stacker project by name.

    Query parameters:
    - name: Project name (required)
    - deleteMedia: If true, attempt to delete associated media files (optional, default: false)
    """
    if not name:
        raise HTTPException(status_code=400, detail="Missing 'name' query parameter")

    if ".." in name or "/" in name or "\\" in name:
        raise HTTPException(status_code=400, detail="Path traversal is not allowed")

    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid project name")

    projects_dir = Path(settings.files_dir) / "clip-stacker" / "projects"
    project_file = projects_dir / f"{safe_name}.json"

    try:
        project_file_resolved = project_file.resolve()
        projects_dir_resolved = projects_dir.resolve()
        if not project_file_resolved.is_relative_to(projects_dir_resolved):
            raise HTTPException(status_code=403, detail="Forbidden")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=403, detail="Forbidden")

    if not project_file.exists():
        raise HTTPException(status_code=404, detail=f"Project '{name}' not found")

    # Try to extract clip IDs from project for media cleanup
    deleted_media_count = 0
    if deleteMedia:
        try:
            project_data = json.loads(project_file.read_text(encoding="utf-8"))
            clips = project_data.get("payload", {}).get("clips", [])
            media_dir = Path(settings.files_dir) / "clip-stacker" / "media"
            
            # Attempt to delete media files associated with each clip
            for clip in clips:
                clip_id = clip.get("id")
                if clip_id:
                    # Look for files starting with the clip ID
                    for media_file in media_dir.glob(f"{clip_id}-*"):
                        try:
                            media_file.unlink()
                            deleted_media_count += 1
                        except Exception as exc:
                            logger.warning("Failed to delete associated media %s: %s", media_file.name, exc)
        except Exception as exc:
            logger.warning("Error during media cleanup for project %s: %s", safe_name, exc)
            # Don't block project deletion on cleanup errors (best-effort)

    project_file.unlink()
    result = {"status": "success", "message": f"Project deleted: {safe_name}"}
    if deleteMedia:
        result["deleted_media_count"] = deleted_media_count
    return result


@router.options("/clip-stacker/media")
async def clip_stacker_media_options():
    """Handle OPTIONS preflight for media upload endpoint."""
    return Response(
        status_code=204,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS, HEAD",
            "Access-Control-Allow-Headers": "Content-Type, Authorization",
            "Access-Control-Max-Age": "86400",
        }
    )


@router.post("/clip-stacker/media", response_model=dict)
async def clip_stacker_media_upload(
    request: Request,
    file: UploadFile = File(...),
    name: str = Form(...),
):
    """Upload a media file for clip-stacker.

    Form fields:
    - file: Binary media file (required)
    - name: Desired filename hint (required)

    Response:
    {
        "url": "https://storage.example.com/files/clip-stacker/media/..."
    }
    """
    if ".." in name or "/" in name or "\\" in name:
        raise HTTPException(status_code=400, detail="Path traversal is not allowed")

    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid filename")

    media_dir = Path(settings.files_dir) / "clip-stacker" / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    dest = media_dir / safe_name
    try:
        if not dest.resolve().is_relative_to(media_dir.resolve()):
            raise HTTPException(status_code=403, detail="Forbidden")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=403, detail="Forbidden")

    content = await file.read()
    dest.write_bytes(content)

    rel_path = f"clip-stacker/media/{safe_name}"
    try:
        await ftp_client.upload(dest, rel_path)
    except Exception as exc:
        logger.warning("FTP upload failed for clip-stacker media (non-fatal): %s", exc)

    base_url = str(settings.static_base_url).rstrip("/")
    public_url = f"{base_url}/{rel_path}"

    return {"url": public_url, "local_path": rel_path, "size_bytes": dest.stat().st_size}


@router.get("/clip-stacker/media", response_model=dict)
async def clip_stacker_media_list(request: Request, prefix: str = None):
    """List media files in clip-stacker/media directory.

    Query parameter:
    - prefix: Optional prefix to filter files (e.g., a clip ID or project name)

    Response:
    {
        "media": [
            {"name": "filename", "size": 1024, "url": "https://..."},
            ...
        ]
    }
    """
    media_dir = Path(settings.files_dir) / "clip-stacker" / "media"
    media_dir.mkdir(parents=True, exist_ok=True)

    media_files = []
    try:
        for file_path in sorted(media_dir.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True):
            if not file_path.is_file():
                continue
            
            filename = file_path.name
            
            # Filter by prefix if provided
            if prefix:
                if not filename.startswith(prefix):
                    continue
            
            size_bytes = file_path.stat().st_size
            base_url = str(settings.static_base_url).rstrip("/")
            public_url = f"{base_url}/clip-stacker/media/{filename}"
            
            media_files.append({
                "name": filename,
                "size": size_bytes,
                "url": public_url,
            })
    except Exception as exc:
        logger.error("Error listing media files: %s", exc)
        raise HTTPException(status_code=500, detail="Error listing media files")

    return {"media": media_files}


@router.delete("/clip-stacker/media/{filename}", response_model=dict)
async def clip_stacker_media_delete(request: Request, filename: str):
    """Delete a media file from clip-stacker/media.

    Path parameter:
    - filename: The filename to delete (with path-traversal protection)

    Response:
    {
        "status": "success",
        "message": "Media file deleted: {filename}"
    }
    """
    if not filename:
        raise HTTPException(status_code=400, detail="Missing filename")

    # Reject path traversal attempts
    if ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Path traversal is not allowed")

    media_dir = Path(settings.files_dir) / "clip-stacker" / "media"
    media_file = media_dir / filename

    # Ensure the resolved path is within media_dir (prevent traversal)
    try:
        media_file_resolved = media_file.resolve()
        media_dir_resolved = media_dir.resolve()
        if not media_file_resolved.is_relative_to(media_dir_resolved):
            raise HTTPException(status_code=403, detail="Forbidden")
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Unexpected error checking path traversal for media %s: %s", filename, exc)
        raise HTTPException(status_code=403, detail="Forbidden")

    if not media_file.exists():
        raise HTTPException(status_code=404, detail=f"Media file '{filename}' not found")

    try:
        media_file.unlink()
    except Exception as exc:
        logger.error("Failed to delete media file %s: %s", filename, exc)
        raise HTTPException(status_code=500, detail="Failed to delete media file")

    return {"status": "success", "message": f"Media file deleted: {filename}"}
