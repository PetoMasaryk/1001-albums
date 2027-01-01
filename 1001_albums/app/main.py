"""1001 Albums companion -- FastAPI application.

Serves the JSON API under ``/api`` and the static single-page UI from ``app/static``.
All frontend URLs are relative, so the same app works behind Home Assistant Ingress
(which mounts it under a path prefix) without any changes.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import database

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ProgressUpdate(BaseModel):
    """Partial update of an album's progress; omitted fields stay unchanged."""

    heard: bool | None = Field(default=None, description="Mark the album heard or unheard")
    rating: float | None = Field(
        default=None, description="Rating in half-star steps from 0.5 to 5.0; null clears it"
    )
    notes: str | None = Field(default=None, max_length=10_000, description="Free-text notes")

    @field_validator("heard")
    @classmethod
    def _heard_not_null(cls, value: bool | None) -> bool:
        if value is None:
            raise ValueError("heard must be true or false")
        return value

    @field_validator("rating")
    @classmethod
    def _rating_is_half_step(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if not 0.5 <= value <= 5.0 or (value * 2) != round(value * 2):
            raise ValueError("rating must be between 0.5 and 5.0 in 0.5 steps")
        return float(value)


@asynccontextmanager
async def lifespan(_: FastAPI):
    database.init_db()
    yield


app = FastAPI(title="1001 Albums", version="0.1.0", lifespan=lifespan)


# --------------------------------------------------------------------------- API


@app.get("/api/health")
def health() -> dict[str, str]:
    """Simple liveness probe."""
    return {"status": "ok"}


@app.get("/api/albums")
def list_albums() -> dict[str, list[dict]]:
    """The full catalogue in book order, with the user's progress merged in."""
    return {"albums": database.list_albums()}


@app.get("/api/albums/{album_id}")
def get_album(album_id: int) -> dict:
    """A single album with progress."""
    album = database.get_album(album_id)
    if album is None:
        raise HTTPException(status_code=404, detail="Album not found")
    return album


@app.patch("/api/albums/{album_id}/progress")
def patch_progress(album_id: int, update: ProgressUpdate) -> dict:
    """Update heard state, rating and/or notes and return the updated album.

    Setting a rating on an album that is not heard yet also marks it heard.
    """
    changes = update.model_dump(exclude_unset=True)
    album = database.update_progress(album_id, changes)
    if album is None:
        raise HTTPException(status_code=404, detail="Album not found")
    return album


@app.get("/api/stats")
def get_stats() -> dict:
    """Aggregate progress statistics (for the UI header and future HA sensors)."""
    return database.stats()


# Static single-page UI. Mounted last so the API routes above take precedence.
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
