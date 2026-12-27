"""Pydantic models and enums for the GCS-backed app."""

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field


# ========================= MODELS =========================
class ItemPayload(BaseModel):
    name: str
    author: str
    description: Optional[str] = ""
    type: str = "song"
    data: dict
    rating: Optional[int] = None

class MetaData(BaseModel):
    id: str
    name: str
    author: str
    date: str
    type: str
    description: Optional[str] = ""
    filename: str
    rating: Optional[int] = None
    genre: Optional[str] = None
    last_played: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    coordinate: Optional[int] = None
    stars: Optional[float] = None
    rating_count: Optional[int] = None
    play_count: Optional[int] = None
    updated_at: Optional[str] = None
    thumbnail: Optional[str] = None
    thumbnail_url: Optional[str] = None

class ShaderMeta(MetaData):
    thumbnail: Optional[str] = None
    thumbnail_url: Optional[str] = None
    category: Optional["ShaderCategory"] = None
    params: Optional[List["ShaderParam"]] = None

class ShaderUploadPayload(BaseModel):
    name: str
    author: str
    description: Optional[str] = ""
    tags: Optional[List[str]] = Field(default_factory=list)
    category: Optional["ShaderCategory"] = None
    coordinate: Optional[int] = None
    params: Optional[List["ShaderParam"]] = None

class ShaderListResponse(BaseModel):
    shaders: List["ShaderMeta"]


class SortBy(str, Enum):
    date = "date"
    updated_at = "updated_at"
    rating = "rating"
    name = "name"
    last_played = "last_played"
    genre = "genre"
    coordinate = "coordinate"

class ShaderCategory(str, Enum):
    generative = "generative"
    reactive = "reactive"
    transition = "transition"
    filter = "filter"
    distortion = "distortion"

CATEGORY_GROUPS = {
    "procedural": ["generative", "reactive"],
    "effects": ["filter", "distortion"],
    "animation": ["transition"],
}
class SampleMetaUpdatePayload(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    rating: Optional[int] = Field(None, ge=1, le=10)
    genre: Optional[str] = None
    last_played: Optional[str] = None

class ShaderParam(BaseModel):
    name: str
    label: Optional[str] = None
    default: float = 0.5
    min: float = 0.0
    max: float = 1.0
    step: Optional[float] = 0.01
    description: Optional[str] = ""

class MetaPatch(BaseModel):
    name: Optional[str] = None
    rating: Optional[int] = Field(None, ge=0, le=10)
    genre: Optional[str] = None
    tags: Optional[List[str]] = None
    last_played: Optional[str] = None
    coordinate: Optional[int] = None
    params: Optional[List[ShaderParam]] = None
    updated_at: Optional[str] = None

class CoordinateSyncPayload(BaseModel):
    coordinates: dict
    overwrite: bool = False

ShaderMeta.model_rebuild()
ShaderUploadPayload.model_rebuild()
ShaderListResponse.model_rebuild()
