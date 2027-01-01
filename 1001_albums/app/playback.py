"""Tracks what is currently — or was last — playing on the Music Assistant players.

The auto-heard poller feeds every Home Assistant poll into :func:`observe`; the
``/api/now-playing`` endpoint serves the resulting snapshot. While a player is playing or
paused the snapshot is live; when playback stops (player idle/off) the last album, track
and position at the moment it stopped are kept, so the UI can still show what was playing
and where it was stopped. The snapshot is persisted in SQLite and survives restarts.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from . import album_match, database

log = logging.getLogger("uvicorn.error")

SETTINGS_KEY = "last_playback"
_ACTIVE_STATES = {"playing": 0, "paused": 1}
_snapshot: dict[str, Any] | None = None
_loaded = False


def _load() -> None:
    global _snapshot, _loaded
    if _loaded:
        return
    _loaded = True
    raw = database.get_setting(SETTINGS_KEY)
    if not raw:
        return
    try:
        data = json.loads(raw)
    except ValueError:
        return
    _snapshot = data if isinstance(data, dict) else None


def _persist() -> None:
    if _snapshot is not None:
        database.set_setting(SETTINGS_KEY, json.dumps(_snapshot, ensure_ascii=False))


def parse_datetime(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp from Home Assistant into an aware datetime."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def elapsed_seconds(media: dict[str, Any], state: str, now: datetime) -> float:
    """Elapsed position of the track: anchored position plus elapsed wall time while playing."""
    position = _number(media.get("position")) or 0.0
    updated = parse_datetime(media.get("position_updated_at"))
    duration = _number(media.get("duration"))
    if state == "playing" and updated is not None:
        position += max(0.0, (now - updated).total_seconds())
    if duration:
        position = min(position, duration)
    return max(0.0, position)


def _media_from_attributes(attributes: dict[str, Any]) -> dict[str, Any] | None:
    if not (attributes.get("media_title") or attributes.get("media_content_id")):
        return None
    return {
        "title": attributes.get("media_title") or "",
        "artist": attributes.get("media_artist") or "",
        "album_name": attributes.get("media_album_name") or "",
        "content_id": attributes.get("media_content_id") or "",
        "duration": _number(attributes.get("media_duration")),
        "position": _number(attributes.get("media_position")) or 0.0,
        "position_updated_at": (
            attributes.get("media_position_updated_at")
            if isinstance(attributes.get("media_position_updated_at"), str)
            else None
        ),
    }


def _identity(snapshot: dict[str, Any] | None) -> tuple:
    if not snapshot:
        return ()
    return (
        snapshot.get("state"),
        (snapshot.get("player") or {}).get("entity_id"),
        (snapshot.get("album") or {}).get("id"),
        (snapshot.get("media") or {}).get("content_id"),
        (snapshot.get("media") or {}).get("title"),
    )


def observe(
    players: list[dict[str, Any]],
    states: dict[str, dict[str, Any]],
    now: datetime | None = None,
) -> None:
    """Update the snapshot from the currently playing/paused Music Assistant players."""
    global _snapshot
    _load()
    now = now or datetime.now(timezone.utc)

    candidates = []
    for player in players:
        state = states.get(player.get("entity_id", "")) or {}
        state_value = state.get("state")
        if state_value not in _ACTIVE_STATES:
            continue
        attributes = state.get("attributes") or {}
        media = _media_from_attributes(attributes)
        if media is None:
            continue
        candidates.append((_ACTIVE_STATES[state_value], player, state_value, attributes, media))

    if candidates:
        candidates.sort(key=lambda item: (item[0], str(item[1].get("name") or "").lower()))
        _, player, state_value, attributes, media = candidates[0]
        album = album_match.find_album(attributes)
        album_summary = None
        if album is not None:
            album_summary = {
                "id": album["id"],
                "album": album["album"],
                "artist": album["artist"],
                "cover_url": album["cover_url"],
            }
        snapshot = {
            "active": True,
            "state": state_value,
            "player": {
                "entity_id": player.get("entity_id", ""),
                "name": player.get("name") or player.get("entity_id", ""),
            },
            "album": album_summary,
            "media": media,
            "observed_at": now.isoformat(timespec="seconds"),
        }
        changed = _identity(snapshot) != _identity(_snapshot) or not (_snapshot or {}).get("active")
        _snapshot = snapshot
        if changed:
            _persist()
        return

    # Nothing playing or paused: freeze the last active snapshot at the stop position.
    if _snapshot and _snapshot.get("active"):
        stopped = dict(_snapshot)
        media = dict(stopped.get("media") or {})
        media["position"] = round(elapsed_seconds(media, str(stopped.get("state") or ""), now), 1)
        media["position_updated_at"] = None
        stopped.update(
            {
                "active": False,
                "state": "stopped",
                "media": media,
                "stopped_at": now.isoformat(timespec="seconds"),
            }
        )
        _snapshot = stopped
        _persist()


def current() -> dict[str, Any]:
    """Snapshot enriched with the elapsed position at the time of the call."""
    _load()
    if not _snapshot:
        return {"active": False, "state": None, "player": None, "album": None, "media": None}
    now = datetime.now(timezone.utc)
    result = dict(_snapshot)
    media = dict(result.get("media") or {})
    media["elapsed"] = round(elapsed_seconds(media, str(result.get("state") or ""), now), 1)
    result["media"] = media
    return result
