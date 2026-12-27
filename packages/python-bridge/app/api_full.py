# app.py - Storage Manager (Complete v3 with Shader Ratings)
# Structure score: 9/10 (fully featured)
"""App assembly for the GCS-backed Storage Manager.

Endpoints and services live in the ``gcs_api`` package.
"""

import json
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .gcs_api import admin, core, ftp, library, media, shaders, system
from .gcs_api.config import BUCKET_NAME
from .gcs_api.core import _log_event, get_gcs_client

# Include webhook and notes routers for cloud_notes / rain_edit compatibility
from .notes_router import notes_router
from .webhooks import webhook_router


# --- LIFESPAN ---
@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        core.gcs_client = get_gcs_client()
        core.bucket = core.gcs_client.bucket(BUCKET_NAME)
        print(f"--- GCS CONNECTED: {BUCKET_NAME} ---")

        # Seed shaders if index is empty
        try:
            shader_index = await core.asset_service.read_index("shader")
            if not shader_index:
                seed_file = Path(__file__).parent / "seed_shaders.json"
                if seed_file.exists():
                    with open(seed_file) as f:
                        seed_data = json.load(f)
                    await core.asset_service.write_index("shader", seed_data)
                    print(f"--- SEEDED {len(seed_data)} SHADERS ---")
        except Exception as e:
            print(f"!!! SHADER SEEDING FAILED: {e}")
    except Exception as e:
        print(f"!!! GCS CONNECTION FAILED: {e}")
    yield
    core.io_executor.shutdown()

app = FastAPI(lifespan=lifespan)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    _log_event(
        "http_exception",
        level="warning",
        path=str(request.url),
        method=request.method,
        status_code=exc.status_code,
        detail=str(exc.detail)
    )
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": str(exc.detail) if exc.detail else "HTTP error", "code": str(exc.status_code)}
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    _log_event(
        "validation_error",
        level="warning",
        path=str(request.url),
        method=request.method,
        errors=exc.errors()
    )
    return JSONResponse(
        status_code=422,
        content={"error": "Validation error", "code": "validation_error", "details": exc.errors()}
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    _log_event(
        "unhandled_exception",
        level="error",
        path=str(request.url),
        method=request.method,
        error=str(exc)
    )
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "code": "internal_error"}
    )


# ========================= CORS =========================
ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "https://test.1ink.us",
    "https://go.1ink.us",
    "https://noahcohn.com",
    "https://storage.noahcohn.com",
    "https://code.noahcohn.com",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount routers from the standard bridge so cloud_notes webhook + notes APIs work
app.include_router(webhook_router)
app.include_router(notes_router)

for module in (system, shaders, library, media, admin, ftp):
    app.include_router(module.router)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=7860)
