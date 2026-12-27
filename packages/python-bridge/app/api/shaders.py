"""Shader library endpoints, including the LCD table maps derived from shaders."""

import json
import logging
import re as _re
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from ..config import settings

logger = logging.getLogger(__name__)
router = APIRouter()


# ====================== Models ======================

class ShaderParam(BaseModel):
    """Shader parameter definition."""
    name: str
    label: Optional[str] = None
    default: float = 0.5
    min: float = 0.0
    max: float = 1.0
    step: Optional[float] = 0.01
    description: Optional[str] = ""

class ShaderMetadata(BaseModel):
    id: str
    name: str
    author: str = ""
    date: str = ""
    type: str = "shader"
    description: str = ""
    filename: str = ""
    tags: List[str] = []
    rating: Optional[int] = Field(None, ge=0, le=5)  # 0-5 stars, 0 = errors
    source: str = "upload"
    original_id: Optional[str] = None
    format: str = "wgsl"
    converted: bool = False
    has_errors: bool = False
    params: Optional[List[ShaderParam]] = None  # Shader parameters


class ShaderRatingUpdate(BaseModel):
    rating: int = Field(..., ge=0, le=5, description="Rating 0-5 stars. 0 = has errors")
    notes: Optional[str] = None


class MetaPatch(BaseModel):
    """Partial update for shader metadata."""
    name: Optional[str] = None
    author: Optional[str] = None
    description: Optional[str] = None
    tags: Optional[List[str]] = None
    params: Optional[List[ShaderParam]] = None  # NEW: Support for shader params


class ShaderListResponse(BaseModel):
    shaders: List[ShaderMetadata]
    total: int
    page: int = 1
    per_page: int = 100
    total_pages: int = 1


class MapConfig(BaseModel):
    id: str
    name: str
    baseColor: str = "#00d9ff"
    accentColor: str = "#ffffff"
    scanlineIntensity: float = 0.25
    pixelGridIntensity: float = 0.8
    subpixelIntensity: float = 0.6
    glowIntensity: float = 1.0
    backgroundPattern: str = "hex"
    animationSpeed: float = 0.5
    musicTrackId: Optional[str] = None
    shaderUrl: Optional[str] = None
    adventureGoals: Optional[List[str]] = None
    # Extra fields from map_config are allowed via model_config
    model_config = {"extra": "allow"}


class MapListResponse(BaseModel):
    maps: List[MapConfig]
    total: int


# ====================== Helpers ======================

def _get_shaders_dir() -> Path:
    """Get the shaders storage directory."""
    base = Path(settings.files_dir)
    shaders_dir = base / "shaders"
    shaders_dir.mkdir(parents=True, exist_ok=True)
    return shaders_dir


_SHADER_ID_RE = _re.compile(r"^[a-zA-Z0-9_\-]+$")

def _validate_shader_id(shader_id: str) -> None:
    """Validate shader_id to prevent path traversal."""
    if not shader_id or not _SHADER_ID_RE.match(shader_id):
        raise HTTPException(status_code=400, detail="Invalid shader ID")


def _load_shader_meta(shader_dir: Path) -> Optional[dict]:
    """Load shader metadata from its meta.json file."""
    meta_file = shader_dir / "meta.json"
    if not meta_file.exists():
        return None
    try:
        with open(meta_file, "r") as f:
            return json.load(f)
    except json.JSONDecodeError:
        return None


def _save_shader_meta(shader_dir: Path, meta: dict) -> None:
    """Save shader metadata to its meta.json file."""
    meta_file = shader_dir / "meta.json"
    with open(meta_file, "w") as f:
        json.dump(meta, f, indent=2)


# ====================== Endpoints ======================

@router.get("/shaders", response_model=ShaderListResponse)
async def list_shaders(
    page: int = Query(1, ge=1),
    per_page: int = Query(100, ge=1, le=1000),
    tag: Optional[str] = None,
    rating: Optional[int] = None,
    sort_by: str = Query("name", pattern="^(name|date|rating)$"),
    all: bool = Query(False, description="Return every shader in one response, ignoring pagination."),
):
    """List all shaders with pagination, filtering, and sorting.

    Pass ``all=true`` to receive the complete set in a single response, which
    avoids clients having to loop over pages (the previous behavior left
    callers fetching only the first 100 unless they paginated manually).
    """
    shaders_dir = _get_shaders_dir()
    shaders = []
    
    for shader_dir in sorted(shaders_dir.iterdir()):
        if not shader_dir.is_dir():
            continue
        meta = _load_shader_meta(shader_dir)
        if meta:
            # Filter by tag if specified
            if tag and tag not in meta.get("tags", []):
                continue
            # Filter by rating if specified
            if rating is not None and meta.get("rating") != rating:
                continue
            shaders.append(meta)
    
    # Sort shaders
    reverse = sort_by in ("rating", "date")
    if sort_by == "rating":
        shaders.sort(key=lambda s: s.get("rating", 0) or 0, reverse=reverse)
    elif sort_by == "date":
        shaders.sort(key=lambda s: s.get("date", ""), reverse=reverse)
    elif sort_by == "name":
        shaders.sort(key=lambda s: s.get("name", "").lower())
    
    total = len(shaders)

    if all:
        return ShaderListResponse(
            shaders=shaders,
            total=total,
            page=1,
            per_page=total or 1,
            total_pages=1,
        )

    total_pages = max(1, (total + per_page - 1) // per_page)
    start = (page - 1) * per_page
    end = start + per_page

    return ShaderListResponse(
        shaders=shaders[start:end],
        total=total,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
    )


@router.get("/maps", response_model=MapListResponse)
async def list_maps():
    """List all LCD table maps derived from shaders tagged 'lcd-map'."""
    shaders_dir = _get_shaders_dir()
    maps = []
    base_url = settings.static_base_url
    
    for shader_dir in sorted(shaders_dir.iterdir()):
        if not shader_dir.is_dir():
            continue
        meta = _load_shader_meta(shader_dir)
        if not meta:
            continue
        tags = meta.get("tags", [])
        if "lcd-map" not in tags:
            continue
        
        # Extract map config from params or top-level fields
        params = meta.get("params", {})
        if isinstance(params, list):
            # Convert list of ShaderParam to dict
            params = {p.get("name"): p.get("default") for p in params if isinstance(p, dict)}
        elif params is None:
            params = {}
        
        shader_id = meta.get("id", shader_dir.name)
        # Merge top-level map_config dict if present
        map_config_raw = meta.get("map_config", {})
        if isinstance(map_config_raw, dict):
            params = {**params, **map_config_raw}

        map_config = MapConfig(
            id=shader_id,
            name=meta.get("name", shader_id),
            baseColor=params.get("baseColor", params.get("base_color", "#00d9ff")),
            accentColor=params.get("accentColor", params.get("accent_color", "#ffffff")),
            scanlineIntensity=float(params.get("scanlineIntensity", params.get("scanline_intensity", 0.25))),
            pixelGridIntensity=float(params.get("pixelGridIntensity", params.get("pixel_grid_intensity", 0.8))),
            subpixelIntensity=float(params.get("subpixelIntensity", params.get("subpixel_intensity", 0.6))),
            glowIntensity=float(params.get("glowIntensity", params.get("glow_intensity", 1.0))),
            backgroundPattern=params.get("backgroundPattern", params.get("background_pattern", "hex")),
            animationSpeed=float(params.get("animationSpeed", params.get("animation_speed", 0.5))),
            musicTrackId=params.get("musicTrackId", params.get("music_track_id")),
            shaderUrl=f"{base_url}/shaders/{shader_id}/code",
            adventureGoals=params.get("adventureGoals", params.get("adventure_goals")),
        )
        maps.append(map_config)
    
    return MapListResponse(maps=maps, total=len(maps))


@router.post("/shaders/upload")
async def upload_shader(
    file: UploadFile = File(...),
    name: str = Form(...),
    description: str = Form(""),
    tags: str = Form(""),
    author: str = Form("ford442"),
    shader_id: Optional[str] = Form(None),
):
    """Upload a .wgsl shader file with metadata (multipart form)."""
    if not file.filename or not file.filename.endswith(".wgsl"):
        raise HTTPException(status_code=400, detail="Only .wgsl files allowed")

    # Derive shader_id from form field or filename
    sid = shader_id or Path(file.filename).stem
    _validate_shader_id(sid)

    shaders_dir = _get_shaders_dir()
    shader_dir = shaders_dir / sid
    shader_dir.mkdir(parents=True, exist_ok=True)

    # Save the WGSL file
    wgsl_path = shader_dir / f"{sid}.wgsl"
    content = await file.read()
    with open(wgsl_path, "wb") as f:
        f.write(content)

    # Build / merge metadata
    tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else []
    meta = {
        "id": sid,
        "name": name or sid,
        "author": author,
        "date": datetime.now(timezone.utc).isoformat(),
        "type": "shader",
        "description": description,
        "filename": f"{sid}.wgsl",
        "tags": tag_list,
        "rating": None,
        "source": "upload",
        "original_id": None,
        "format": "wgsl",
        "converted": False,
        "has_errors": False,
        "params": None,
    }
    _save_shader_meta(shader_dir, meta)

    return {"success": True, "id": sid, "meta": meta}


@router.get("/shaders/{shader_id}", response_model=ShaderMetadata)
async def get_shader(shader_id: str):
    """Get a single shader's metadata by ID."""
    _validate_shader_id(shader_id)
    shaders_dir = _get_shaders_dir()
    shader_dir = shaders_dir / shader_id
    
    if not shader_dir.exists():
        raise HTTPException(status_code=404, detail="Shader not found")
    
    meta = _load_shader_meta(shader_dir)
    if not meta:
        raise HTTPException(status_code=404, detail="Shader metadata not found")
    
    return ShaderMetadata(**meta)


@router.post("/shaders", response_model=ShaderMetadata)
async def create_shader(shader_data: dict):
    """Create a new shader entry."""
    shader_id = shader_data.get("id")
    if not shader_id:
        raise HTTPException(status_code=400, detail="Shader ID is required")
    
    shaders_dir = _get_shaders_dir()
    shader_dir = shaders_dir / shader_id
    shader_dir.mkdir(parents=True, exist_ok=True)
    
    # Set defaults
    meta = {
        "id": shader_id,
        "name": shader_data.get("name", shader_id),
        "author": shader_data.get("author", ""),
        "date": datetime.now(timezone.utc).isoformat(),
        "type": "shader",
        "description": shader_data.get("description", ""),
        "filename": f"{shader_id}.wgsl",
        "tags": shader_data.get("tags", []),
        "rating": shader_data.get("rating"),
        "source": shader_data.get("source", "upload"),
        "original_id": shader_data.get("original_id"),
        "format": shader_data.get("format", "wgsl"),
        "converted": shader_data.get("converted", False),
        "has_errors": shader_data.get("has_errors", False),
        "params": shader_data.get("params"),  # Save params if provided
    }
    
    _save_shader_meta(shader_dir, meta)
    
    # Write shader code if provided
    code = shader_data.get("code")
    if code:
        shader_file = shader_dir / f"{shader_id}.wgsl"
        with open(shader_file, "w") as f:
            f.write(code)
    
    return ShaderMetadata(**meta)


@router.put("/shaders/{shader_id}", response_model=ShaderMetadata)
async def update_shader(shader_id: str, payload: MetaPatch):
    """Update shader metadata (including params)."""
    _validate_shader_id(shader_id)
    shaders_dir = _get_shaders_dir()
    shader_dir = shaders_dir / shader_id
    
    if not shader_dir.exists():
        raise HTTPException(status_code=404, detail="Shader not found")
    
    meta = _load_shader_meta(shader_dir)
    if not meta:
        raise HTTPException(status_code=404, detail="Shader metadata not found")
    
    # Update fields if provided
    updated = {}
    if payload.name is not None:
        meta["name"] = payload.name
        updated["name"] = payload.name
    if payload.author is not None:
        meta["author"] = payload.author
        updated["author"] = payload.author
    if payload.description is not None:
        meta["description"] = payload.description
        updated["description"] = payload.description
    if payload.tags is not None:
        meta["tags"] = payload.tags
        updated["tags"] = f"{len(payload.tags)} tags"
    # NEW: Handle params update
    if payload.params is not None:
        meta["params"] = [p.model_dump() for p in payload.params]
        updated["params"] = f"{len(payload.params)} parameters"
    
    if updated:
        meta["date"] = datetime.now(timezone.utc).isoformat()
        _save_shader_meta(shader_dir, meta)
        logger.info(f"Updated shader {shader_id}: {updated}")
    
    return ShaderMetadata(**meta)


@router.post("/shaders/{shader_id}/rate")
async def rate_shader(shader_id: str, rating_update: ShaderRatingUpdate):
    """Rate a shader or mark it as having errors (rating=0)."""
    _validate_shader_id(shader_id)
    shaders_dir = _get_shaders_dir()
    shader_dir = shaders_dir / shader_id
    
    if not shader_dir.exists():
        raise HTTPException(status_code=404, detail="Shader not found")
    
    meta = _load_shader_meta(shader_dir)
    if not meta:
        raise HTTPException(status_code=404, detail="Shader metadata not found")
    
    meta["rating"] = rating_update.rating
    meta["has_errors"] = rating_update.rating == 0
    if rating_update.notes:
        meta["rating_notes"] = rating_update.notes
    
    _save_shader_meta(shader_dir, meta)
    
    return {
        "shader_id": shader_id,
        "rating": rating_update.rating,
        "has_errors": meta["has_errors"],
        "message": "Rating updated successfully"
    }


@router.get("/shaders/{shader_id}/rating")
async def get_shader_rating(shader_id: str):
    """Get a shader's current rating."""
    _validate_shader_id(shader_id)
    shaders_dir = _get_shaders_dir()
    shader_dir = shaders_dir / shader_id
    
    if not shader_dir.exists():
        raise HTTPException(status_code=404, detail="Shader not found")
    
    meta = _load_shader_meta(shader_dir)
    if not meta:
        raise HTTPException(status_code=404, detail="Shader metadata not found")
    
    return {
        "shader_id": shader_id,
        "rating": meta.get("rating"),
        "has_errors": meta.get("has_errors", False),
        "notes": meta.get("rating_notes", "")
    }


@router.get("/shaders/{shader_id}/code")
async def get_shader_code(shader_id: str):
    """Get a shader's WGSL source code."""
    _validate_shader_id(shader_id)
    shaders_dir = _get_shaders_dir()
    shader_dir = shaders_dir / shader_id
    
    if not shader_dir.exists():
        raise HTTPException(status_code=404, detail="Shader not found")
    
    # Try to read the .wgsl file
    wgsl_file = shader_dir / f"{shader_id}.wgsl"
    if not wgsl_file.exists():
        # Try alternative names
        for f in shader_dir.glob("*.wgsl"):
            wgsl_file = f
            break
    
    if not wgsl_file.exists():
        raise HTTPException(status_code=404, detail="Shader code not found")
    
    try:
        with open(wgsl_file, "r") as f:
            code = f.read()
        return {"id": shader_id, "code": code}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read shader: {str(e)}")


@router.get("/shaders-errors")
async def list_shaders_with_errors():
    """List all shaders that have been marked with errors (rating=0)."""
    shaders_dir = _get_shaders_dir()
    error_shaders = []
    
    for shader_dir in shaders_dir.iterdir():
        if not shader_dir.is_dir():
            continue
        meta = _load_shader_meta(shader_dir)
        if meta and meta.get("has_errors"):
            error_shaders.append({
                "id": meta.get("id"),
                "name": meta.get("name"),
                "rating": meta.get("rating"),
                "notes": meta.get("rating_notes", "")
            })
    
    return {"shaders_with_errors": error_shaders, "total": len(error_shaders)}
