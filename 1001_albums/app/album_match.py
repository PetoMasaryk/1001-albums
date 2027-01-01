"""Match Music Assistant media metadata to catalogue albums.

Music Assistant reports the media that is playing through Home Assistant's ``media_player``
state attributes (``media_album_name``, ``media_album_artist``, ``media_artist``). These
helpers normalize titles/artists (case, punctuation, edition suffixes like "(Expanded
Edition)", a leading "The") so the playing album can be found in the catalogue.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from . import database

_PARENTHESES_RE = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_index: dict[str, list[dict[str, Any]]] | None = None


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


def _load_index() -> dict[str, list[dict[str, Any]]]:
    index: dict[str, list[dict[str, Any]]] = {}
    for album in database.list_albums():
        index.setdefault(normalize_title(album["album"]), []).append(album)
    return index


def reset_cache() -> None:
    """Forget the cached catalogue index (used after tests or catalogue changes)."""
    global _index
    _index = None


def find_album(attributes: dict[str, Any]) -> dict[str, Any] | None:
    """Return the catalogue album matching the media metadata, if any."""
    global _index
    album_title = attributes.get("media_album_name")
    if not album_title:
        return None
    if _index is None:
        _index = _load_index()
    artist_names = [
        name
        for name in (attributes.get("media_album_artist"), attributes.get("media_artist"))
        if name
    ]
    for album in _index.get(normalize_title(str(album_title)), []):
        if any(artist_matches(album["artist"], str(artist)) for artist in artist_names):
            return album
    return None
