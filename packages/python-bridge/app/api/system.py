"""Service health endpoint."""

from datetime import datetime, timezone

from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "service": "storage-manager-api",
        "timestamp": datetime.now(timezone.utc).isoformat()
    }
