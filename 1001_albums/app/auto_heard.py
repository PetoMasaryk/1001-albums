"""Background album completion detection.

Polls Home Assistant for Music Assistant players that are currently playing. A track
counts as played once it reaches ``TRACK_COMPLETION`` of its duration. When at least
``ALBUM_COMPLETION`` of the album's tracks (distinct tracks, total taken from MA's queue)
were played, the album is marked as heard with source ``auto``.

If Home Assistant is unavailable, or an album cannot be matched to the catalogue or its
track count cannot be read from the queue, nothing is marked; the manual toggle and the
"rating implies heard" rule still work.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import unicodedata
from datetime import datetime, timezone
from typing import Any

from . import database, ha, ma, ma_playlists

log = logging.getLogger("uvicorn.error")

TRACK_COMPLETION = 0.8  # share of a track's duration that counts as "played"
ALBUM_COMPLETION = 0.8  # share of an album's tracks needed to mark it heard
QUEUE_LIMIT = 100  # max queue items read from MA when counting an album's tracks
POLL_SECONDS = float(os.environ.get("HA_POLL_SECONDS") or "5")
QUEUE_RETRY_SECONDS = 30.0

_PARENTHESES_RE = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")


def normalize(text: str) -> str:
    """Lowercase ASCII-ish form with punctuation collapsed to single spaces."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = text.lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def normalize_title(text: str) -> str:
    """Normalized album title with edition suffixes like "(Remastered)" removed."""
    return normalize(_PARENTHESES_RE.sub(" ", text or ""))


def normalize_artist(text: str) -> str:
    """Normalized artist name without a leading "the"."""
    normalized = normalize(text or "")
    return normalized[4:] if normalized.startswith("the ") else normalized


def artist_matches(target: str, candidate: str) -> bool:
    a, b = normalize_artist(target), normalize_artist(candidate)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    tokens_a, tokens_b = set(a.split()), set(b.split())
    smaller = min(len(tokens_a), len(tokens_b))
    return smaller > 0 and len(tokens_a & tokens_b) / smaller >= 0.6


def parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def playback_progress(attributes: dict[str, Any], now: datetime) -> tuple[str | None, float]:
    """Return (track key, fraction of the track played so far) for a playing player."""
    track_key = attributes.get("media_content_id")
    if not track_key:
        title = attributes.get("media_title")
        if not title:
            return None, 0.0
        track_key = f"{title}|{attributes.get('media_artist') or ''}"

    duration = attributes.get("media_duration")
    position = attributes.get("media_position")
    if not duration or position is None:
        return track_key, 0.0

    elapsed = float(position)
    updated = parse_datetime(attributes.get("media_position_updated_at"))
    if updated is not None:
        elapsed += max(0.0, (now - updated).total_seconds())
    return track_key, min(1.0, max(0.0, elapsed / float(duration)))


class AutoHeardTracker:
    """In-memory listening progress per album, resolved against the catalogue."""

    def __init__(self) -> None:
        self._title_index: dict[str, list[dict[str, Any]]] = {}
        self._played: dict[int, set[str]] = {}  # album id -> distinct track keys played
        self._track_totals: dict[int, int] = {}  # album id -> tracks on the album
        self._queue_retry_after: dict[int, float] = {}
        self._queue_warned: dict[int, float] = {}  # album id -> last queue-error log time

    def _load_catalogue(self) -> None:
        index: dict[str, list[dict[str, Any]]] = {}
        for album in database.list_albums():
            index.setdefault(normalize_title(album["album"]), []).append(album)
        self._title_index = index

    def match_album(self, attributes: dict[str, Any]) -> dict[str, Any] | None:
        """Match the media now playing on a player to a catalogue album."""
        album_title = attributes.get("media_album_name")
        if not album_title:
            return None
        candidates = self._title_index.get(normalize_title(album_title), [])
        artist_names = [
            name
            for name in (attributes.get("media_album_artist"), attributes.get("media_artist"))
            if name
        ]
        for album in candidates:
            if any(artist_matches(album["artist"], artist) for artist in artist_names):
                return album
        return None

    async def _queue_track_total(self, entity_id: str, album: dict[str, Any]) -> int | None:
        """Count the album's distinct tracks in the player's Music Assistant queue.

        Raises ``ha.HaError`` when the queue cannot be read from Home Assistant; returns
        ``None`` when the queue has no (matching) items yet.
        """
        queue = await ha.get_queue(entity_id, limit=QUEUE_LIMIT)
        items = queue.get("queue_items") or []
        if not isinstance(items, list):
            return None
        target_title = normalize_title(album["album"])
        spotify_id = album.get("spotify_id") or ""
        track_uris: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            media_item = item.get("media_item") or {}
            album_info = media_item.get("album") or {}
            album_uri = str(album_info.get("uri") or "")
            album_name = normalize_title(str(album_info.get("name") or ""))
            if album_name != target_title and not (spotify_id and spotify_id in album_uri):
                continue
            uri = media_item.get("uri") or item.get("queue_item_id") or item.get("name")
            if uri:
                track_uris.add(str(uri))
        return len(track_uris) or None

    async def poll_once(self) -> None:
        """One polling pass over all Music Assistant players."""
        if not self._title_index:
            self._load_catalogue()

        players = await ha.get_ma_players()
        if not players:
            return
        states = {state["entity_id"]: state for state in await ha.get_states() if isinstance(state, dict)}
        now = datetime.now(timezone.utc)
        monotonic_now = time.monotonic()

        for player in players:
            entity_id = player["entity_id"]
            state = states.get(entity_id)
            if not state or state.get("state") != "playing":
                continue
            attributes = state.get("attributes") or {}
            album = self.match_album(attributes)
            if album is None:
                continue

            track_key, fraction = playback_progress(attributes, now)
            if track_key and fraction >= TRACK_COMPLETION:
                self._played.setdefault(album["id"], set()).add(track_key)

            if album["id"] not in self._track_totals:
                if monotonic_now < self._queue_retry_after.get(album["id"], 0.0):
                    continue
                try:
                    total = await self._queue_track_total(entity_id, album)
                except ha.HaError as exc:
                    if monotonic_now - self._queue_warned.get(album["id"], -1e9) > 60.0:
                        log.warning(
                            "Could not read Music Assistant queue for album %s (%s) via %s: %s",
                            album["id"],
                            album["album"],
                            entity_id,
                            exc,
                        )
                        self._queue_warned[album["id"]] = monotonic_now
                    total = None
                if total:
                    self._track_totals[album["id"]] = total
                else:
                    self._queue_retry_after[album["id"]] = monotonic_now + QUEUE_RETRY_SECONDS
                    continue

            total = self._track_totals[album["id"]]
            played = len(self._played.get(album["id"], ()))
            needed = max(1, round(total * ALBUM_COMPLETION))
            if not album["heard"] and played >= needed:
                database.update_progress(album["id"], {"heard": True}, source="auto")
                album["heard"] = True
                album["heard_source"] = "auto"
                log.info(
                    "Auto-marked album %s (%s) as heard: %d of %d tracks played",
                    album["id"],
                    album["album"],
                    played,
                    total,
                )
                if ma.configured():
                    ma_playlists.notify()


async def run_loop() -> None:
    """Background loop started with the app; never lets an error stop the task."""
    tracker = AutoHeardTracker()
    last_error_log = 0.0
    while True:
        try:
            await tracker.poll_once()
            last_error_log = 0.0
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - keep the background task alive
            now = time.monotonic()
            if now - last_error_log > 60:
                log.warning("Auto-heard poll failed: %s", exc)
                last_error_log = now
        await asyncio.sleep(POLL_SECONDS)
