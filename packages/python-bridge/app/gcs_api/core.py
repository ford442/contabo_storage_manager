"""Shared runtime state and services: GCS client, cache, logging and index access.

``gcs_client`` and ``bucket`` are assigned at startup, so other modules must
reach them as ``core.bucket`` rather than importing the names directly.
"""

import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from aiocache import Cache
from google.cloud import storage
from google.oauth2 import service_account

from .config import CREDENTIALS_JSON, STORAGE_MAP


# --- GLOBAL OBJECTS ---
gcs_client = None
bucket = None
io_executor = ThreadPoolExecutor(max_workers=20)
cache = Cache(Cache.MEMORY)
INDEX_LOCK = asyncio.Lock()

# ------------------------ structured logging ------------------------
_log_handler = logging.StreamHandler()
_log_handler.setFormatter(logging.Formatter("%(message)s"))
_logger = logging.getLogger("storage_manager")
_logger.setLevel(logging.DEBUG)
if not _logger.handlers:
    _logger.addHandler(_log_handler)
    _logger.propagate = False


def _log_event(event: str, level: str = "info", **kwargs):
    payload = {"event": event, "ts": datetime.utcnow().isoformat() + "Z", **kwargs}
    message = json.dumps(payload, default=str)
    if level == "debug":
        _logger.debug(message)
    elif level == "warning":
        _logger.warning(message)
    else:
        _logger.info(message)


async def cache_get(key):
    value = await cache.get(key)
    if value is None:
        _log_event("cache_miss", level="debug", key=key)
    else:
        _log_event("cache_hit", level="debug", key=key)
    return value


async def cache_set(key, value, ttl=None):
    await cache.set(key, value, ttl=ttl)
    _log_event("cache_set", level="debug", key=key, ttl=ttl)


async def cache_delete(key):
    await cache.delete(key)
    _log_event("cache_delete", level="debug", key=key)


async def cache_clear():
    await cache.clear()
    _log_event("cache_clear", level="debug")


# ========================= HELPERS =========================
def get_gcs_client():
    if CREDENTIALS_JSON:
        cred_info = json.loads(CREDENTIALS_JSON)
        creds = service_account.Credentials.from_service_account_info(cred_info)
        return storage.Client(credentials=creds)
    return storage.Client()

async def run_io(func, *args, **kwargs):
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(io_executor, lambda: func(*args, **kwargs))


# --- GCS I/O HELPERS ---
def _read_json_sync(blob_path):
    blob = bucket.blob(blob_path)
    if blob.exists():
        return json.loads(blob.download_as_text())
    return []
def _write_json_sync(blob_path, data):
    blob = bucket.blob(blob_path)
    # Upload as JSON string with correct content type
    blob.upload_from_string(
        json.dumps(data),
        content_type='application/json'
    )

class AssetService:
    """Abstraction layer for asset index operations and cache management.

    The service centralizes reading and writing GCS-backed JSON indexes,
    applying an asyncio lock on index writes and invalidating cached results
    for affected asset categories.
    """

    def __init__(self, storage_map=None, index_lock=None, cache_obj=None):
        self.storage_map = storage_map or STORAGE_MAP
        self.index_lock = index_lock or INDEX_LOCK
        self.cache = cache_obj or cache

    def get_index_config(self, type: str):
        """Return the storage configuration for a given asset type.

        Falls back to the default configuration when the requested type
        is not explicitly mapped.
        """
        return self.storage_map.get(type, self.storage_map["default"])

    async def read_index(self, type: str) -> list:
        """Read and return the JSON index for the requested asset type.

        Returns an empty list if the index file is missing or malformed.
        """
        config = self.get_index_config(type)
        result = await run_io(_read_json_sync, config["index"])
        return result if isinstance(result, list) else []

    async def write_index(self, type: str, data: list):
        """Write a complete index payload and clear related cached entries."""
        config = self.get_index_config(type)
        async with self.index_lock:
            await run_io(_write_json_sync, config["index"], data)
            await self.clear_cache(type)
        _log_event("index_write", type=type, index=config["index"], count=len(data))

    def create_meta(self, payload, item_type: str, item_id: str) -> dict:
        """Build a normalized metadata dictionary for an indexed asset.

        Accepts either a dict or a Pydantic model and returns an index-ready
        JSON-compatible metadata dictionary.
        """
        values = {}
        if hasattr(payload, "dict") and callable(payload.dict):
            values = payload.dict()
        elif isinstance(payload, dict):
            values = payload
        else:
            values = {
                key: getattr(payload, key)
                for key in dir(payload)
                if not key.startswith("_") and hasattr(payload, key)
            }

        now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        return {
            "id": item_id,
            "type": item_type,
            "name": values.get("name") or "",
            "author": values.get("author") or "Unknown",
            "description": values.get("description") or "",
            "date": values.get("date") or now,
            "filename": values.get("filename") or values.get("name") or "",
            "rating": values.get("rating"),
            "genre": values.get("genre"),
            "last_played": values.get("last_played"),
            "tags": values.get("tags") or [],
            "coordinate": values.get("coordinate"),
            "stars": values.get("stars"),
            "rating_count": values.get("rating_count"),
            "play_count": values.get("play_count"),
            "updated_at": values.get("updated_at"),
            "thumbnail": values.get("thumbnail"),
            "thumbnail_url": values.get("thumbnail_url"),
            "category": values.get("category"),
        }

    async def clear_cache(self, type: str = None):
        """Clear cached entries for a single type or flush the entire cache."""
        if type is None:
            await self.cache.clear()
            return

        type_terms = [f"{type}:", f":{type}", f"{type}s", f"{type}_", f"{type}-"]
        if hasattr(self.cache, "keys"):
            try:
                keys = await self.cache.keys("*")
                for key in keys:
                    if any(term in key for term in type_terms) or key == "library:all":
                        await self.cache.delete(key)
                return
            except Exception:
                pass

        await self.cache.clear()

asset_service = AssetService()
