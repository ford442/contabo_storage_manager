"""JSON payload webhooks: generic, GitHub and cloud_notes."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request

from ..config import settings
from ..ftp_client import ftp_client
from ..models import FileUploadResponse
from ..notes_router import _slugify
from .common import _ts_slug, _verify_signature


logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/generic", response_model=FileUploadResponse)
async def generic_webhook(
    request: Request,
    signature: Optional[str] = Header(None, alias="X-Hub-Signature-256"),
):
    """Generic webhook that accepts any JSON with source, event, data fields."""
    body = await request.body()
    
    if not _verify_signature(body, signature):
        raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=422, detail="Invalid JSON")

    source = payload.get("source", "unknown")
    event = payload.get("event", "unknown")
    
    # Save to webhooks/generic/
    rel_dir = f"webhooks/{source}"
    base_dir = Path(settings.files_dir) / rel_dir
    base_dir.mkdir(parents=True, exist_ok=True)
    
    filename = f"{_ts_slug()}_{source}_{event}.json"
    file_path = base_dir / filename
    file_path.write_text(json.dumps(payload, indent=2))
    
    rel_path = f"{rel_dir}/{filename}"
    remote_path = await ftp_client.upload(file_path, rel_path)

    return FileUploadResponse(
        status="success",
        message=f"Saved to {rel_dir}",
        files=[rel_path],
        remote_files=[remote_path] if remote_path else None,
    )


@router.post("/github", response_model=FileUploadResponse)
async def github_webhook(
    request: Request,
    x_github_event: Optional[str] = Header(None),
    signature: Optional[str] = Header(None, alias="X-Hub-Signature-256"),
):
    """GitHub webhook handler."""
    body = await request.body()
    
    if not _verify_signature(body, signature):
        raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=422, detail="Invalid JSON")

    event = x_github_event or "unknown"
    repo = payload.get("repository", {}).get("full_name", "unknown")
    
    # Save to webhooks/github/
    rel_dir = "webhooks/github"
    base_dir = Path(settings.files_dir) / rel_dir
    base_dir.mkdir(parents=True, exist_ok=True)
    
    filename = f"{_ts_slug()}_{repo.replace('/', '_')}_{event}.json"
    file_path = base_dir / filename
    file_path.write_text(json.dumps(payload, indent=2))
    
    rel_path = f"{rel_dir}/{filename}"
    remote_path = await ftp_client.upload(file_path, rel_path)

    return FileUploadResponse(
        status="success",
        message=f"GitHub event saved",
        files=[rel_path],
        remote_files=[remote_path] if remote_path else None,
    )


@router.post("/notes", response_model=FileUploadResponse)
async def notes_webhook(
    request: Request,
    signature: Optional[str] = Header(None, alias="X-Hub-Signature-256"),
):
    """Cloud Notes webhook - receives structured note data from cloud_notes app.
    
    Stores notes as timestamped JSON files under notes/webhook/ directory.
    Supports encrypted content that the frontend decrypts client-side.
    """
    # Browser apps like cloud_notes cannot compute HMAC signatures without
    # exposing the webhook secret in client-side code. This endpoint is
    # intentionally open for direct browser-to-server sync.
    body = await request.body()

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=422, detail="Invalid JSON")

    # Validate required fields
    source = payload.get("source", "cloud_notes")
    event = payload.get("event", "note.unknown")
    data = payload.get("data", {})
    
    if not data:
        raise HTTPException(status_code=422, detail="Missing data field")

    # Extract note fields
    note_id = data.get("id") or _ts_slug()
    title = data.get("title", "Untitled")
    content = data.get("content", "")
    subject = data.get("subject", "General")
    section = data.get("section", "Inbox")
    tags = data.get("tags", "")
    author = data.get("author", "User")
    description = data.get("description", "")
    updated_at = data.get("updatedAt") or datetime.now(timezone.utc).isoformat()

    # Build note JSON structure
    note_data = {
        "id": note_id,
        "title": title,
        "content": content,  # May be encrypted (ENC:v1:...)
        "subject": subject,
        "section": section,
        "tags": tags,
        "author": author,
        "description": description,
        "updatedAt": updated_at,
        "source": source,
        "event": event,
        "receivedAt": datetime.now(timezone.utc).isoformat()
    }

    # Save to notes/webhook/ directory
    rel_dir = "notes/webhook"
    base_dir = Path(settings.files_dir) / rel_dir
    base_dir.mkdir(parents=True, exist_ok=True)
    
    # Use timestamp + sanitized title as filename
    safe_title = "".join(c if c.isalnum() or c in "._-" else "_" for c in title)
    filename = f"{_ts_slug()}_{safe_title}.json"
    file_path = base_dir / filename
    file_path.write_text(json.dumps(note_data, indent=2), encoding="utf-8")
    
    rel_path = f"{rel_dir}/{filename}"
    
    # Also save as a simple markdown file for easy access
    # Extract/decrypt hint for markdown version (if encrypted, note it)
    md_content = content
    if content.startswith("ENC:v1:"):
        md_content = f"<!-- Encrypted content - use cloud_notes app to decrypt -->\n\n<!-- {content[:50]}... -->"
    
    md_dir = Path(settings.files_dir) / "notes"
    md_dir.mkdir(parents=True, exist_ok=True)
    slug = _slugify(title)
    md_filename = f"{slug}.md"
    md_path = md_dir / md_filename
    
    # Build markdown with frontmatter
    md_output = f"""---
id: {note_id}
title: {title}
subject: {subject}
section: {section}
tags: {tags}
author: {author}
updatedAt: {updated_at}
---

{md_content}
"""
    md_path.write_text(md_output, encoding="utf-8")
    md_rel_path = f"notes/{md_filename}"
    
    # Upload to external storage (non-fatal)
    remote_path = None
    md_remote_path = None
    try:
        remote_path = await ftp_client.upload(file_path, rel_path)
    except Exception as exc:
        logger.warning("FTP upload failed for note JSON (non-fatal): %s", exc)
    try:
        md_remote_path = await ftp_client.upload(md_path, md_rel_path)
    except Exception as exc:
        logger.warning("FTP upload failed for note markdown (non-fatal): %s", exc)

    return FileUploadResponse(
        status="success",
        message=f"Note saved: {title}",
        files=[rel_path, md_rel_path],
        remote_files=[p for p in [remote_path, md_remote_path] if p],
    )
