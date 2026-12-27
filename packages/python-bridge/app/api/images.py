"""Recorded image endpoints, backed by images.json."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter
from pydantic import BaseModel

from ..config import settings

router = APIRouter()


class ImageRecord(BaseModel):
    url: str
    description: Optional[str] = None
    tags: List[str] = []


@router.get("/images")
async def list_images():
    """List all recorded images."""
    base = Path(settings.files_dir)
    images_file = base / "images.json"
    
    if not images_file.exists():
        return {"images": []}
    
    with open(images_file, "r") as f:
        return json.load(f)


@router.post("/images")
async def record_image(record: ImageRecord):
    """Record a new image."""
    base = Path(settings.files_dir)
    images_file = base / "images.json"
    
    data = {"images": []}
    if images_file.exists():
        with open(images_file, "r") as f:
            data = json.load(f)
    
    image_entry = {
        "url": record.url,
        "description": record.description,
        "tags": record.tags,
        "recorded_at": datetime.now(timezone.utc).isoformat()
    }
    data["images"].append(image_entry)
    
    with open(images_file, "w") as f:
        json.dump(data, f, indent=2)
    
    return image_entry
