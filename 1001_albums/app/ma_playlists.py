"""Keeps two Music Assistant library playlists in sync with listening progress.

* ``1001 Albums – Unheard`` — every album not heard yet (that is available on Spotify)
* ``1001 Albums – Heard``   — every album heard

The playlists live in Music Assistant's built-in provider, so they show up in the Music
Assistant apps (including the mobile app) and can be played on any Music Assistant player:
the phone's local player, speakers, etc.

Albums are added by their album URI (``spotify://album/<id>``); Music Assistant expands
albums into tracks server-side, so a full initial sync only sends a few dozen batches.
Track URIs are resolved through Music Assistant (and cached in SQLite) only when an album
has to be removed from a playlist again.

A single background worker reconciles pending changes; the app pokes it after every
progress change and it also retries periodically. If Music Assistant is unreachable,
changes stay pending and the next attempt catches up.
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

ADD_BATCH_SIZE = 25  # albums per add call (album URIs are expanded by Music Assistant)
REMOVE_BATCH_SIZE = 200  # tracks per remove call
RETRY_SECONDS = float(os.environ.get("MA_SYNC_RETRY_SECONDS") or "60")
IDLE_SECONDS = float(os.environ.get("MA_SYNC_IDLE_SECONDS") or "600")

_wake = asyncio.Event()
_status: dict[str, Any] = {
    "last_sync": None,
    "last_error": None,
    "phase": None,  # 'removing' | 'adding' while a sync pass is running
    "total": 0,
    "done": 0,
}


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
        "phase": _status["phase"],
        "total": _status["total"],
        "done": _status["done"],
    }


def _desired_bucket(row: dict[str, Any]) -> str:
    return "heard" if row["heard"] else "unheard"


def _album_uri(row: dict[str, Any]) -> str:
    return f"spotify://album/{row['spotify_id']}"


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


async def _remove_from_playlists(
    client: ma.MaClient,
    playlists: dict[str, str],
    leaving: list[dict[str, Any]],
    failed: set[int],
) -> None:
    """Remove albums that left a playlist (those with a previous bucket)."""
    for bucket, db_id in playlists.items():
        rows = [row for row in leaving if row["bucket"] == bucket]
        if not rows:
            continue
        current = await client.get_playlist_tracks(db_id)
        positions_by_uri: dict[str, int] = {}
        for item in current:
            uri = item.get("uri")
            position = item.get("position")
            if isinstance(uri, str) and position is not None:
                positions_by_uri[uri] = int(position)
        if not positions_by_uri:
            continue  # playlist is empty: nothing to remove

        positions: set[int] = set()
        for row in rows:
            try:
                uris = await _album_track_uris(client, row)
            except ma.MaError as exc:
                failed.add(row["id"])
                log.warning(
                    "Could not resolve tracks for album %s (%s): %s", row["id"], row["album"], exc
                )
                continue
            if not uris:
                log.info(
                    "Album %s (%s) has no playable Spotify tracks; skipping removal from %s",
                    row["id"],
                    row["album"],
                    PLAYLIST_NAMES[bucket],
                )
                continue
            positions.update(positions_by_uri[uri] for uri in uris if uri in positions_by_uri)

        ordered = sorted(positions)
        try:
            for start in range(0, len(ordered), REMOVE_BATCH_SIZE):
                await client.remove_playlist_tracks(db_id, ordered[start : start + REMOVE_BATCH_SIZE])
        except ma.MaError as exc:
            # Positions may have shifted; retry the whole bucket on the next pass.
            failed.update(row["id"] for row in rows)
            log.warning(
                "Could not remove albums from %s: %s", PLAYLIST_NAMES[bucket], exc
            )
            continue
        log.info("Removed %d track(s) from %s", len(ordered), PLAYLIST_NAMES[bucket])


async def _add_to_playlists(
    client: ma.MaClient,
    playlists: dict[str, str],
    entering: list[dict[str, Any]],
    failed: set[int],
) -> None:
    """Add albums to their desired playlist as album URIs, in batches."""
    for bucket, db_id in playlists.items():
        rows = [
            row
            for row in entering
            if _desired_bucket(row) == bucket and row["id"] not in failed
        ]
        if not rows:
            continue
        total = len(rows)
        for start in range(0, total, ADD_BATCH_SIZE):
            batch = rows[start : start + ADD_BATCH_SIZE]
            try:
                await client.add_playlist_tracks(db_id, [_album_uri(row) for row in batch])
            except ma.MaError as exc:
                failed.update(row["id"] for row in batch)
                log.warning(
                    "Could not add %d album(s) to %s: %s", len(batch), PLAYLIST_NAMES[bucket], exc
                )
                break
            for row in batch:
                database.set_playlist_bucket(row["id"], bucket)
            _status["done"] = min(_status["total"], _status["done"] + len(batch))
            log.info(
                "Added %d album(s) to %s (%d/%d)",
                len(batch),
                PLAYLIST_NAMES[bucket],
                min(start + len(batch), total),
                total,
            )


async def _sync_once() -> None:
    """Reconcile the Music Assistant playlists with the current heard state."""
    if not ma.configured():
        return
    pending = [row for row in database.playlist_plan() if row["bucket"] != _desired_bucket(row)]
    if not pending:
        return

    _status["total"] = len(pending)
    _status["done"] = 0
    failed: set[int] = set()
    log.info("Syncing Music Assistant playlists: %d album(s) pending", len(pending))
    async with ma.MaClient(ma.MA_URL, ma.MA_TOKEN) as client:
        playlists = await _ensure_playlists(client)

        # Albums that were in one playlist and now belong to the other (or to none) are
        # removed from their old playlist first. Track lists are resolved only for these.
        leaving = [row for row in pending if row["bucket"] is not None]
        if leaving:
            _status["phase"] = "removing"
            log.info("Removing %d album(s) from their previous playlists", len(leaving))
            await _remove_from_playlists(client, playlists, leaving, failed)

        # Every pending album is added to its desired playlist. Music Assistant expands the
        # album URIs into tracks server-side, so this is just a handful of batched calls.
        _status["phase"] = "adding"
        await _add_to_playlists(client, playlists, pending, failed)

    _status["phase"] = None
    if failed:
        raise ma.MaError(f"{len(failed)} album(s) could not be synced; will retry")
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
            _status["phase"] = None
            _status["last_error"] = str(exc)
            log.warning("Music Assistant playlist sync failed: %s", exc)

        timeout = RETRY_SECONDS if database.playlist_pending_count() else IDLE_SECONDS
        try:
            await asyncio.wait_for(_wake.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass
