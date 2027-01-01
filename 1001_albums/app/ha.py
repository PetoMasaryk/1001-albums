"""Minimal Home Assistant Core REST client used by the app.

When running as the Home Assistant App (add-on), Supervisor injects ``SUPERVISOR_TOKEN``
and proxies the Core API at ``http://supervisor/core/api``, so no configuration is needed.

For local development outside Home Assistant, set ``HA_API_URL`` (for example
``http://homeassistant.local:8123/api``) and ``HA_TOKEN``. When no token is available the
HA-backed features (play in Music Assistant, automatic heard detection) are disabled and
the app works as a plain checklist.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

API_URL = (os.environ.get("HA_API_URL") or "http://supervisor/core/api").rstrip("/")
TOKEN = (os.environ.get("HA_TOKEN") or os.environ.get("SUPERVISOR_TOKEN") or "").strip()
TIMEOUT = httpx.Timeout(8.0, connect=4.0)

PLAY_MEDIA_SERVICE = "/services/music_assistant/play_media"
GET_QUEUE_SERVICE = "/services/music_assistant/get_queue"

# All entities of the Music Assistant integration, filtered to media_player entities.
# Rendered by Home Assistant's template API and returned as a comma-separated list.
PLAYERS_TEMPLATE = (
    "{{ integration_entities('music_assistant') "
    "| select('match', '^media_player\\.') | list | join(',') }}"
)


class HaError(Exception):
    """Home Assistant is not configured or a request to it failed."""


def configured() -> bool:
    """Whether a Home Assistant API token is available."""
    return bool(TOKEN)


async def _request(
    method: str,
    path: str,
    *,
    params: dict[str, str] | None = None,
    json: dict[str, Any] | None = None,
) -> httpx.Response:
    if not TOKEN:
        raise HaError("Home Assistant API is not available")
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT, headers={"Authorization": f"Bearer {TOKEN}"}
        ) as client:
            response = await client.request(method, API_URL + path, params=params, json=json)
    except httpx.HTTPError as exc:
        raise HaError(f"Could not reach Home Assistant: {exc}") from exc
    if response.status_code >= 400:
        detail = response.text.strip().replace("\n", " ")[:200] or f"HTTP {response.status_code}"
        raise HaError(f"Home Assistant returned {response.status_code}: {detail}")
    return response


async def get_states() -> list[dict[str, Any]]:
    """All entity states (``GET /api/states``)."""
    response = await _request("GET", "/states")
    data = response.json()
    return data if isinstance(data, list) else []


async def _ma_entity_ids_from_template() -> list[str]:
    response = await _request("POST", "/template", json={"template": PLAYERS_TEMPLATE})
    return [
        part.strip()
        for part in response.text.split(",")
        if part.strip().startswith("media_player.")
    ]


async def get_ma_players() -> list[dict[str, str]]:
    """Discover Music Assistant media_player entities exposed by Home Assistant.

    Primary source is Home Assistant's ``integration_entities()`` template helper; if the
    template API fails, states are scanned for the attributes the Music Assistant
    integration sets on its media players.
    """
    states = await get_states()
    by_id = {
        state["entity_id"]: state for state in states if isinstance(state, dict) and state.get("entity_id")
    }

    try:
        entity_ids = await _ma_entity_ids_from_template()
    except HaError:
        entity_ids = [
            entity_id
            for entity_id, state in by_id.items()
            if entity_id.startswith("media_player.")
            and (
                "mass_player_type" in (state.get("attributes") or {})
                or "active_queue" in (state.get("attributes") or {})
            )
        ]

    players = []
    for entity_id in dict.fromkeys(entity_ids):
        state = by_id.get(entity_id)
        if state is None:
            continue
        attributes = state.get("attributes") or {}
        players.append(
            {
                "entity_id": entity_id,
                "name": attributes.get("friendly_name") or entity_id,
                "state": state.get("state") or "unknown",
            }
        )
    players.sort(key=lambda player: player["name"].lower())
    return players


async def play_album(entity_id: str, spotify_album_id: str) -> None:
    """Start playing a Spotify album on a Music Assistant player."""
    await _request(
        "POST",
        PLAY_MEDIA_SERVICE,
        json={
            "entity_id": entity_id,
            "media_id": f"spotify://album/{spotify_album_id}",
            "media_type": "album",
            "enqueue": "play",
        },
    )


async def get_queue(entity_id: str, limit: int = 100) -> dict[str, Any]:
    """Fetch the current queue of a Music Assistant player (service response)."""
    response = await _request(
        "POST",
        GET_QUEUE_SERVICE,
        params={"return_response": "1"},
        json={"entity_id": entity_id, "limit": limit},
    )
    try:
        data = response.json()
    except ValueError:
        return {}
    service_response = data.get("service_response")
    return service_response if isinstance(service_response, dict) else {}
