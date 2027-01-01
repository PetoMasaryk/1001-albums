"""Minimal Music Assistant websocket API client.

Used for the optional playlist sync: when a Music Assistant URL and a long-lived token are
configured (add-on options ``ma_url`` / ``ma_token``, or env vars ``MA_URL`` / ``MA_TOKEN``
for development), the app keeps two Music Assistant library playlists in sync with your
progress. When not configured, the app works without Music Assistant and logs why.

The Music Assistant URL can be auto-detected when running as the Home Assistant App: the
Supervisor knows the installed Music Assistant add-on (``hassio_api: true`` in config.yaml).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any

import httpx
import websockets

log = logging.getLogger("uvicorn.error")

OPTIONS_PATH = Path(os.environ.get("OPTIONS_PATH", "/data/options.json"))
MA_ADDON_SLUG = "music_assistant"
DEFAULT_MA_PORT = 8095
# Internal hostname of the official Music Assistant add-on, used when Supervisor discovery fails.
DEFAULT_MA_ADDON_URL = "http://d5369777-music-assistant:8095"

MA_URL: str | None = None
MA_TOKEN: str | None = None


class MaError(Exception):
    """Music Assistant is not configured or a request to it failed."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


def configured() -> bool:
    """Whether a Music Assistant URL and token are available."""
    return bool(MA_URL and MA_TOKEN)


def _load_options() -> dict[str, Any]:
    """Read add-on options written by Home Assistant Supervisor (if present)."""
    try:
        data = json.loads(OPTIONS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


async def _discover_url() -> str | None:
    """Find the Music Assistant add-on's internal URL via the Supervisor API."""
    token = (os.environ.get("SUPERVISOR_TOKEN") or "").strip()
    if not token:
        return None
    supervisor_url = (os.environ.get("SUPERVISOR_URL") or "http://supervisor").rstrip("/")
    try:
        async with httpx.AsyncClient(
            base_url=supervisor_url, timeout=5.0, headers={"Authorization": f"Bearer {token}"}
        ) as client:
            response = await client.get("/addons")
            response.raise_for_status()
            body = response.json()
            addons = body.get("addons", []) if isinstance(body, dict) else body
            for addon in addons if isinstance(addons, list) else []:
                if not isinstance(addon, dict) or addon.get("slug") != MA_ADDON_SLUG:
                    continue
                hostname = addon.get("hostname")
                if not hostname:
                    info = await client.get(f"/addons/{MA_ADDON_SLUG}/info")
                    if info.status_code == 200:
                        hostname = (info.json() or {}).get("hostname")
                if hostname:
                    return f"http://{hostname}:{DEFAULT_MA_PORT}"
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("Could not auto-detect the Music Assistant URL via Supervisor: %s", exc)
    return None


async def init_config() -> None:
    """Resolve the Music Assistant URL and token from env vars, add-on options and discovery."""
    global MA_URL, MA_TOKEN
    options = _load_options()
    url = (os.environ.get("MA_URL") or str(options.get("ma_url") or "")).strip().rstrip("/")
    token = (os.environ.get("MA_TOKEN") or str(options.get("ma_token") or "")).strip()

    if not token:
        MA_URL, MA_TOKEN = None, None
        log.info(
            "Music Assistant playlist sync disabled: add a Music Assistant long-lived token "
            "in the add-on configuration (ma_token) to enable it"
        )
        return

    if not url:
        url = await _discover_url()
    if not url:
        url = DEFAULT_MA_ADDON_URL
        log.info(
            "Could not auto-detect Music Assistant; using the default add-on URL %s "
            "(set ma_url in the add-on configuration to override)",
            url,
        )

    MA_URL, MA_TOKEN = url, token
    log.info("Music Assistant configured at %s", MA_URL)


def websocket_url(url: str) -> str:
    """Turn a Music Assistant base URL (http/https) into its websocket endpoint."""
    ws = url.replace("https://", "wss://").replace("http://", "ws://").rstrip("/")
    return ws if ws.endswith("/ws") else f"{ws}/ws"


def playlist_db_id(playlist: dict[str, Any] | None) -> str | None:
    """Extract the Music Assistant library playlist id from a playlist payload."""
    if not isinstance(playlist, dict):
        return None
    uri = str(playlist.get("uri") or "")
    match = re.search(r"playlist/(\d+)(?:[/?#]|$)", uri)
    if match:
        return match.group(1)
    item_id = str(playlist.get("item_id") or "")
    return item_id if item_id.isdigit() else None


class MaClient:
    """One Music Assistant websocket connection (connect, authenticate, request/response)."""

    def __init__(self, url: str, token: str) -> None:
        self.url = url
        self.token = token
        self.server_info: dict[str, Any] = {}
        self._ws: Any = None

    async def __aenter__(self) -> "MaClient":
        await self.connect()
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    async def connect(self) -> None:
        try:
            self._ws = await websockets.connect(
                websocket_url(self.url), open_timeout=8, ping_interval=20, max_size=None
            )
            raw_info = await asyncio.wait_for(self._ws.recv(), timeout=8)
        except Exception as exc:  # noqa: BLE001 - surface any connection failure uniformly
            raise MaError(f"Could not connect to Music Assistant at {self.url}: {exc}") from exc
        try:
            info = json.loads(raw_info)
        except ValueError as exc:
            raise MaError("Unexpected handshake from Music Assistant") from exc
        self.server_info = info if isinstance(info, dict) else {}
        if not await self.request("auth", token=self.token):
            raise MaError("Music Assistant rejected the token")
        log.info(
            "Connected to Music Assistant (version %s, schema %s)",
            self.server_info.get("server_version", "?"),
            self.server_info.get("schema_version", "?"),
        )

    async def close(self) -> None:
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:  # noqa: BLE001 - closing a broken socket may fail
                pass
            self._ws = None

    async def request(self, command: str, **args: Any) -> Any:
        """Send an API command and wait for its result."""
        if self._ws is None:
            raise MaError("Not connected to Music Assistant")
        message_id = uuid.uuid4().hex
        payload = {"message_id": message_id, "command": command, "args": args}
        try:
            await self._ws.send(json.dumps(payload))
        except Exception as exc:  # noqa: BLE001
            raise MaError(f"Sending {command} to Music Assistant failed: {exc}") from exc

        partial: list[Any] | None = None
        while True:
            try:
                raw = await asyncio.wait_for(self._ws.recv(), timeout=30)
            except asyncio.TimeoutError as exc:
                raise MaError(f"Timed out waiting for Music Assistant response to {command}") from exc
            except Exception as exc:  # noqa: BLE001
                raise MaError(f"Music Assistant connection lost during {command}: {exc}") from exc
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(message, dict) or message.get("message_id") != message_id:
                continue  # events or responses to other commands
            if "error_code" in message:
                raise MaError(
                    f"Music Assistant error for {command}: {message.get('details') or message.get('error_code')}",
                    code=message.get("error_code"),
                )
            result = message.get("result")
            if message.get("partial"):
                partial = (partial or []) + list(result or [])
                continue
            if partial is not None:
                partial += list(result or [])
                return partial
            return result

    # ------------------------------------------------------------- convenience

    async def get_library_playlists(self) -> list[dict[str, Any]]:
        result = await self.request("music/playlists/library_items", limit=200)
        return [item for item in result or [] if isinstance(item, dict)]

    async def create_playlist(self, name: str) -> dict[str, Any]:
        result = await self.request("music/playlists/create_playlist", name=name)
        return result if isinstance(result, dict) else {}

    async def get_playlist_tracks(self, db_playlist_id: str) -> list[dict[str, Any]]:
        result = await self.request(
            "music/playlists/playlist_tracks",
            item_id=str(db_playlist_id),
            provider_instance_id_or_domain="library",
            force_refresh=True,
            limit=0,
        )
        return [item for item in result or [] if isinstance(item, dict)]

    async def add_playlist_tracks(self, db_playlist_id: str, uris: list[str]) -> Any:
        return await self.request(
            "music/playlists/add_playlist_tracks",
            db_playlist_id=str(db_playlist_id),
            uris=uris,
        )

    async def remove_playlist_tracks(self, db_playlist_id: str, positions: list[int]) -> Any:
        return await self.request(
            "music/playlists/remove_playlist_tracks",
            db_playlist_id=str(db_playlist_id),
            positions_to_remove=positions,
        )

    async def get_album_tracks(self, provider: str, item_id: str) -> list[dict[str, Any]]:
        result = await self.request(
            "music/albums/album_tracks",
            item_id=str(item_id),
            provider_instance_id_or_domain=provider,
            in_library_only=False,
        )
        return [track for track in result or [] if isinstance(track, dict)]
