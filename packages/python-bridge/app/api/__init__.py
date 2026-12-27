"""Storage Manager REST API, served under ``/api``.

``app.main`` mounts ``api_router``. Each submodule owns one resource and
registers its endpoints on its own ``router``.
"""

from fastapi import APIRouter

from . import images, playlists, preset_routes, shaders, share, song_uploads, songs, system, videos

api_router = APIRouter(prefix="/api", tags=["api"])

# Include order is route matching order.
for _module in (shaders, images, songs, song_uploads, videos, share, playlists, preset_routes, system):
    api_router.include_router(_module.router)
