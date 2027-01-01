"""1001 Albums companion -- FastAPI application.

Serves the JSON API under ``/api`` and the static single-page UI from ``app/static``.
All frontend URLs are relative, so the same app works behind Home Assistant Ingress
(which mounts it under a path prefix) without any changes.

When running as a Home Assistant App, the app uses the automatically injected
Supervisor token to talk to Home Assistant Core: it discovers Music Assistant players,
plays albums through them and runs a background task that marks albums as heard once
enough of their tracks were played.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import auto_heard, database, ha, ma, ma_playlists

log = logging.getLogger("uvicorn.error")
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


class PlayRequest(BaseModel):
    """Which Music Assistant player should start playing the album."""

    player: str | None = Field(default=None, description="media_player entity_id of an MA player")


@asynccontextmanager
async def lifespan(_: FastAPI):
    database.init_db()
    await ma.init_config()
    tasks: list[asyncio.Task] = []
    if ha.configured():
        log.info(
            "Home Assistant API configured; auto-heard detection polls every %gs",
            auto_heard.POLL_SECONDS,
        )
        tasks.append(asyncio.create_task(auto_heard.run_loop(), name="auto-heard"))
    else:
        log.info("No Home Assistant API token available; playback and auto-heard detection are disabled")
    if ma.configured():
        log.info(
            "Music Assistant playlist sync enabled: %s / %s",
            ma_playlists.UNHEARD_NAME,
            ma_playlists.HEARD_NAME,
        )
        tasks.append(asyncio.create_task(ma_playlists.run_loop(), name="ma-playlists"))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title="1001 Albums", version="0.3.0", lifespan=lifespan)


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
    if ma.configured():
        ma_playlists.notify()
    return album


@app.get("/api/stats")
def get_stats() -> dict:
    """Aggregate progress statistics (for the UI header and future HA sensors)."""
    return database.stats()


@app.get("/api/ha/status")
async def ha_status() -> dict:
    """Whether Home Assistant is reachable and which Music Assistant players exist."""
    if not ha.configured():
        return {"available": False, "players": []}
    try:
        players = await ha.get_ma_players()
    except ha.HaError as exc:
        log.warning("Home Assistant status check failed: %s", exc)
        return {"available": False, "players": [], "error": str(exc)}
    return {"available": True, "players": players}


@app.post("/api/albums/{album_id}/play")
async def play_album(album_id: int, request: PlayRequest) -> dict:
    """Play an album on a Music Assistant player via Home Assistant."""
    album = database.get_album(album_id)
    if album is None:
        raise HTTPException(status_code=404, detail="Album not found")
    if not album["spotify_id"]:
        raise HTTPException(status_code=400, detail="This album is not available on Spotify")
    if not ha.configured():
        raise HTTPException(status_code=503, detail="Home Assistant API is not available")
    try:
        players = await ha.get_ma_players()
    except ha.HaError as exc:
        log.warning("Play failed for album %s: could not list Music Assistant players: %s", album_id, exc)
        raise HTTPException(status_code=502, detail=f"Could not reach Home Assistant: {exc}") from exc
    if not players:
        log.warning("Play failed for album %s: no available Music Assistant speaker players found", album_id)
        raise HTTPException(status_code=404, detail="No Music Assistant players found")

    names = {item["entity_id"]: item["name"] for item in players}
    player = request.player
    if player is None:
        if len(players) != 1:
            raise HTTPException(status_code=400, detail="Please choose a Music Assistant player")
        player = players[0]["entity_id"]
    if player not in names:
        log.warning("Play failed for album %s: unknown Music Assistant player %r", album_id, player)
        raise HTTPException(status_code=400, detail="Unknown Music Assistant player")

    try:
        await ha.play_album(player, album["spotify_id"])
    except ha.HaError as exc:
        log.warning(
            "Play failed for album %s (%s) on %s via Home Assistant: %s",
            album_id,
            album["album"],
            player,
            exc,
        )
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    log.info("Started album %s (%s) on %s (%s)", album_id, album["album"], player, names[player])
    return {"ok": True, "player": player, "player_name": names[player]}


@app.get("/api/ma/status")
def ma_status() -> dict:
    """Music Assistant playlist sync status (configured, pending albums, last sync, error)."""
    return ma_playlists.status()


@app.post("/api/ma/sync")
def ma_sync_now() -> dict:
    """Ask the background worker to run a playlist sync immediately."""
    if not ma.configured():
        raise HTTPException(status_code=503, detail="Music Assistant is not configured")
    ma_playlists.notify()
    return {"ok": True}


# Static single-page UI. Mounted last so the API routes above take precedence.
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
