"""Keeps two Music Assistant library playlists in sync with listening progress.

* ``1001 Albums – Unheard`` — every album not heard yet (that is available on Spotify)
* ``1001 Albums – Heard``   — every album heard

The playlists live in Music Assistant's built-in provider, so they show up in the Music
Assistant apps (including the mobile app) and can be played on any Music Assistant player:
the phone's local player, speakers, etc.

Album track URIs are resolved once through Music Assistant and cached in SQLite. A single
background worker reconciles pending changes; the app pokes it after every progress change
and it also retries periodically. If Music Assistant is unreachable, changes stay pending
and the next attempt catches up.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from . import database, ma

log = logging.getLogger("uvicorn.error")

UNHEARD_NAME = "1001 Albums – Unheard"
HEARD_NAME = "1001 Albums – Heard"
PLAYLIST_NAMES = {"unheard": UNHEARD_NAME, "heard": HEARD_NAME}

ADD_BATCH_SIZE = 100
REMOVE_BATCH_SIZE = 200
RETRY_SECONDS = float(os.environ.get("MA_SYNC_RETRY_SECONDS") or "60")
IDLE_SECONDS = float(os.environ.get("MA_SYNC_IDLE_SECONDS") or "600")

_wake = asyncio.Event()
_status: dict[str, Any] = {"last_sync": None, "last_error": None}


def notify() -> None:
    """Signal the sync worker that progress changed."""
    _wake.set()


def status() -> dict[str, Any]:
    """Current playlist sync status (also used by the UI and tests)."""
    return {
        "configured": ma.configured(),
        "unheard_playlist": UNHEARD_NAME,
        "heard_playlist": HEARD_NAME,
        "pending": database.playlist_pending_count() if ma.configured() else 0,
        "last_sync": _status["last_sync"],
        "last_error": _status["last_error"],
    }


def _desired_bucket(row: dict[str, Any]) -> str:
    return "heard" if row["heard"] else "unheard"


async def _ensure_playlists(client: ma.MaClient) -> dict[str, str]:
    """Find (or create) the two Music Assistant library playlists; return their db ids."""
    existing = await client.get_library_playlists()
    by_name = {str(item.get("name")): item for item in existing if item.get("name")}
    result: dict[str, str] = {}
    for bucket, name in PLAYLIST_NAMES.items():
        playlist = by_name.get(name)
        if playlist is None:
            playlist = await client.create_playlist(name)
            log.info("Created Music Assistant playlist %r", name)
        db_id = ma.playlist_db_id(playlist)
        if db_id is None:
            # The create response may not carry the library id; look it up again.
            refreshed = await client.get_library_playlists()
            playlist = next((item for item in refreshed if item.get("name") == name), None)
            db_id = ma.playlist_db_id(playlist)
        if db_id is None:
            raise ma.MaError(f"Could not determine the Music Assistant id of playlist {name!r}")
        result[bucket] = db_id
    return result


async def _album_track_uris(client: ma.MaClient, row: dict[str, Any]) -> list[str]:
    """Track URIs of an album, resolved through Music Assistant and cached in SQLite."""
    cached = database.get_album_track_uris(row["id"])
    if cached is not None:
        return cached
    tracks = await client.get_album_tracks("spotify", row["spotify_id"])
    uris: list[str] = []
    for track in tracks:
        uri = track.get("uri")
        if isinstance(uri, str) and uri and uri not in uris:
            uris.append(uri)
    database.save_album_track_uris(row["id"], uris)
    return uris


async def _sync_once() -> None:
    """Reconcile the Music Assistant playlists with the current heard state."""
    if not ma.configured():
        return
    pending = [row for row in database.playlist_plan() if row["bucket"] != _desired_bucket(row)]
    if not pending:
        return

    log.info("Syncing Music Assistant playlists: %d album(s) pending", len(pending))
    async with ma.MaClient(ma.MA_URL, ma.MA_TOKEN) as client:
        playlists = await _ensure_playlists(client)

        # Resolve track URIs for every pending album (cached after the first time).
        resolved: list[dict[str, Any]] = []
        failures = 0
        for row in pending:
            try:
                uris = await _album_track_uris(client, row)
            except ma.MaError as exc:
                failures += 1
                if failures <= 5:
                    log.warning(
                        "Could not resolve tracks for album %s (%s): %s",
                        row["id"],
                        row["album"],
                        exc,
                    )
                continue
            if not uris:
                log.info(
                    "Album %s (%s) has no playable Spotify tracks; staying out of the playlists",
                    row["id"],
                    row["album"],
                )
                database.set_playlist_bucket(row["id"], _desired_bucket(row))
                continue
            resolved.append({**row, "uris": uris})

        if resolved:
            # Current playlist contents (also used to compute positions for removals).
            current: dict[str, list[dict[str, Any]]] = {}
            for bucket, db_id in playlists.items():
                current[bucket] = await client.get_playlist_tracks(db_id)

            # Remove albums that left a playlist. All positions are computed before any
            # removal so the 1-based positions stay valid within this sync pass.
            for bucket, db_id in playlists.items():
                leaving = [item for item in resolved if item["bucket"] == bucket]
                if not leaving:
                    continue
                positions_by_uri: dict[str, int] = {}
                for item in current[bucket]:
                    uri = item.get("uri")
                    position = item.get("position")
                    if isinstance(uri, str) and position is not None:
                        positions_by_uri[uri] = int(position)
                positions = sorted(
                    {
                        positions_by_uri[uri]
                        for item in leaving
                        for uri in item["uris"]
                        if uri in positions_by_uri
                    }
                )
                for start in range(0, len(positions), REMOVE_BATCH_SIZE):
                    await client.remove_playlist_tracks(db_id, positions[start : start + REMOVE_BATCH_SIZE])
                if positions:
                    log.info("Removed %d track(s) from %s", len(positions), PLAYLIST_NAMES[bucket])

            # Add albums to their new playlist (skip tracks already there, e.g. after a retry).
            for bucket, db_id in playlists.items():
                entering = [item for item in resolved if _desired_bucket(item) == bucket]
                if not entering:
                    continue
                existing = {item.get("uri") for item in current[bucket]}
                uris: list[str] = []
                for item in entering:
                    for uri in item["uris"]:
                        if uri not in existing and uri not in uris:
                            uris.append(uri)
                for start in range(0, len(uris), ADD_BATCH_SIZE):
                    await client.add_playlist_tracks(db_id, uris[start : start + ADD_BATCH_SIZE])
                log.info(
                    "Added %d track(s) from %d album(s) to %s",
                    len(uris),
                    len(entering),
                    PLAYLIST_NAMES[bucket],
                )

            for item in resolved:
                database.set_playlist_bucket(item["id"], _desired_bucket(item))

        if failures:
            raise ma.MaError(f"{failures} album(s) could not be resolved through Music Assistant")
        _status["last_sync"] = database.utcnow()


async def run_loop() -> None:
    """Background worker: syncs when notified and retries pending work periodically."""
    while True:
        _wake.clear()
        try:
            await _sync_once()
            _status["last_error"] = None
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - keep the worker alive
            _status["last_error"] = str(exc)
            log.warning("Music Assistant playlist sync failed: %s", exc)

        timeout = RETRY_SECONDS if database.playlist_pending_count() else IDLE_SECONDS
        try:
            await asyncio.wait_for(_wake.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass
