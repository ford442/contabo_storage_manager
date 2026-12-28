"""Webhook receivers under ``/webhook``, plus static file serving under ``/files``.

``app.main`` mounts ``webhook_router`` and ``files_router``. Each webhook
submodule registers its endpoints on its own ``router``.
"""

from fastapi import APIRouter

from . import audio, clip_stacker, events, image_effects
from .files import files_router


webhook_router = APIRouter(prefix="/webhook", tags=["webhooks"])

# Include order is route matching order.
for _module in (image_effects, audio, events, clip_stacker):
    webhook_router.include_router(_module.router)


__all__ = ["files_router", "webhook_router"]
