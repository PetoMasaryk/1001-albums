"""SQLite storage for the album catalogue and the user's listening progress.

Tables:

* ``albums``   -- static catalogue, (re)seeded from ``albums.json`` on every start.
* ``progress`` -- personal state (heard date, half-star rating, notes), one row per album.
* ``settings`` -- small key/value store (e.g. the last playback snapshot).

Album data is public catalogue data; progress data never leaves the app's data directory.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

# Defaults work when running from the repository root. In Docker both variables are set
# explicitly (ALBUMS_JSON=/app/albums.json, DATA_DIR=/data).
REPO_ROOT = Path(__file__).resolve().parent.parent
ALBUMS_JSON = Path(os.environ.get("ALBUMS_JSON", REPO_ROOT / "albums.json"))
DATA_DIR = Path(os.environ.get("DATA_DIR", REPO_ROOT / "data"))
DB_PATH = DATA_DIR / "app.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS albums (
    id           INTEGER PRIMARY KEY,
    album        TEXT NOT NULL,
    artist       TEXT NOT NULL,
    year         INTEGER NOT NULL,
    genres       TEXT NOT NULL DEFAULT '[]',   -- JSON array
    styles       TEXT NOT NULL DEFAULT '[]',   -- JSON array
    spotify_id   TEXT,
    spotify_url  TEXT,
    cover_url    TEXT,                          -- album art (CDN URL), NULL = show placeholder
    spotify_note TEXT,
    source_url   TEXT
);

CREATE TABLE IF NOT EXISTS progress (
    album_id     INTEGER PRIMARY KEY REFERENCES albums(id) ON DELETE CASCADE,
    heard_at     TEXT,               -- ISO-8601 UTC timestamp, NULL = not heard yet
    heard_source TEXT,               -- 'manual' | 'rating' | 'auto', NULL = not heard
    rating       REAL                -- 0.5 .. 5.0 in 0.5 steps, NULL = unrated
                 CHECK (rating IS NULL OR (rating >= 0.5 AND rating <= 5.0)),
    notes        TEXT NOT NULL DEFAULT '',
    updated_at   TEXT NOT NULL
);

-- Small key/value store for app state that should survive restarts
-- (e.g. the last playback snapshot shown in the now-playing bar).
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL              -- JSON encoded
);
"""

ALBUM_SELECT = """
SELECT a.*, p.heard_at, p.heard_source, p.rating, p.notes
FROM albums a
LEFT JOIN progress p ON p.album_id = a.id
"""


def utcnow() -> str:
    """Current time as an ISO-8601 UTC string."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Open a short-lived connection; commit on success, roll back on error."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create the data directory and tables, migrate old databases, seed the catalogue."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _migrate(conn)
        _seed_albums(conn)


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring databases created by older versions up to the current schema."""
    album_columns = {row["name"] for row in conn.execute("PRAGMA table_info(albums)")}
    if "cover_url" not in album_columns:
        conn.execute("ALTER TABLE albums ADD COLUMN cover_url TEXT")
    progress_columns = {row["name"] for row in conn.execute("PRAGMA table_info(progress)")}
    if "heard_source" not in progress_columns:
        conn.execute("ALTER TABLE progress ADD COLUMN heard_source TEXT")
    # Tables of the removed Music Assistant playlist sync feature (v0.3.x).
    conn.execute("DROP TABLE IF EXISTS playlist_state")
    conn.execute("DROP TABLE IF EXISTS album_tracks")


def _seed_albums(conn: sqlite3.Connection) -> None:
    """Insert/update albums from albums.json without touching progress rows."""
    if not ALBUMS_JSON.is_file():
        raise RuntimeError(f"Album catalogue not found: {ALBUMS_JSON}")
    albums = json.loads(ALBUMS_JSON.read_text(encoding="utf-8"))
    rows = [
        (
            int(album["id"]),
            album["album"],
            album["artist"],
            int(album["year"]),
            json.dumps(album.get("genres") or []),
            json.dumps(album.get("styles") or []),
            album.get("spotify_id"),
            album.get("spotify_url"),
            album.get("cover_url"),
            album.get("spotify_note"),
            album.get("source_url"),
        )
        for album in albums
    ]
    conn.executemany(
        """
        INSERT INTO albums
            (id, album, artist, year, genres, styles, spotify_id, spotify_url, cover_url,
             spotify_note, source_url)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            album        = excluded.album,
            artist       = excluded.artist,
            year         = excluded.year,
            genres       = excluded.genres,
            styles       = excluded.styles,
            spotify_id   = excluded.spotify_id,
            spotify_url  = excluded.spotify_url,
            cover_url    = excluded.cover_url,
            spotify_note = excluded.spotify_note,
            source_url   = excluded.source_url
        """,
        rows,
    )


def _album_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "album": row["album"],
        "artist": row["artist"],
        "year": row["year"],
        "decade": f"{(row['year'] // 10) * 10}s",
        "genres": json.loads(row["genres"]),
        "styles": json.loads(row["styles"]),
        "spotify_id": row["spotify_id"],
        "spotify_url": row["spotify_url"],
        "cover_url": row["cover_url"],
        "spotify_note": row["spotify_note"],
        "source_url": row["source_url"],
        "heard": row["heard_at"] is not None,
        "heard_at": row["heard_at"],
        "heard_source": row["heard_source"],
        "rating": row["rating"],
        "notes": row["notes"] or "",
    }


def list_albums() -> list[dict[str, Any]]:
    """All albums in catalogue order, each with the user's progress merged in."""
    with connect() as conn:
        rows = conn.execute(ALBUM_SELECT + " ORDER BY a.id").fetchall()
    return [_album_from_row(row) for row in rows]


def get_album(album_id: int) -> dict[str, Any] | None:
    """One album with progress, or None when the id is unknown."""
    with connect() as conn:
        row = conn.execute(ALBUM_SELECT + " WHERE a.id = ?", (album_id,)).fetchone()
    return _album_from_row(row) if row else None


def update_progress(
    album_id: int, changes: dict[str, Any], source: str | None = None
) -> dict[str, Any] | None:
    """Apply a partial progress update and return the updated album.

    ``changes`` may contain any of ``heard`` (bool), ``rating`` (float|None) and
    ``notes`` (str|None). Setting a rating on an album that is not marked as heard
    also marks it heard, because only heard albums can be rated.

    ``source`` records how an album became heard: ``manual`` (default for ``heard``),
    ``rating`` (default when a rating implies heard) or ``auto`` (background detection).
    An album that is already heard keeps its original date and source.
    """
    with connect() as conn:
        exists = conn.execute("SELECT 1 FROM albums WHERE id = ?", (album_id,)).fetchone()
        if exists is None:
            return None

        current = conn.execute(
            "SELECT heard_at, heard_source, rating, notes FROM progress WHERE album_id = ?",
            (album_id,),
        ).fetchone()
        heard_at = current["heard_at"] if current else None
        heard_source = current["heard_source"] if current else None
        rating = current["rating"] if current else None
        notes = current["notes"] if current else ""
        now = utcnow()

        if "heard" in changes:
            if changes["heard"]:
                if heard_at is None:
                    heard_at = now
                    heard_source = source or "manual"
            else:
                heard_at = None
                heard_source = None

        if "rating" in changes:
            rating = changes["rating"]
            if rating is not None and heard_at is None:
                heard_at = now
                heard_source = source or "rating"

        if "notes" in changes:
            notes = changes["notes"] or ""

        conn.execute(
            """
            INSERT INTO progress (album_id, heard_at, heard_source, rating, notes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(album_id) DO UPDATE SET
                heard_at     = excluded.heard_at,
                heard_source = excluded.heard_source,
                rating       = excluded.rating,
                notes        = excluded.notes,
                updated_at   = excluded.updated_at
            """,
            (album_id, heard_at, heard_source, rating, notes, now),
        )
        row = conn.execute(ALBUM_SELECT + " WHERE a.id = ?", (album_id,)).fetchone()
    return _album_from_row(row)


def stats() -> dict[str, Any]:
    """Aggregate listening stats (used by the UI header and later by HA sensors)."""
    with connect() as conn:
        totals = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   COALESCE(SUM(CASE WHEN p.heard_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS heard,
                   COALESCE(SUM(CASE WHEN p.rating IS NOT NULL THEN 1 ELSE 0 END), 0) AS rated,
                   AVG(p.rating) AS average_rating
            FROM albums a
            LEFT JOIN progress p ON p.album_id = a.id
            """
        ).fetchone()
        decades = conn.execute(
            """
            SELECT (a.year / 10) * 10 AS decade,
                   COUNT(*) AS total,
                   COALESCE(SUM(CASE WHEN p.heard_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS heard
            FROM albums a
            LEFT JOIN progress p ON p.album_id = a.id
            GROUP BY decade
            ORDER BY decade
            """
        ).fetchall()
        ratings = conn.execute(
            """
            SELECT rating, COUNT(*) AS count
            FROM progress
            WHERE rating IS NOT NULL
            GROUP BY rating
            ORDER BY rating
            """
        ).fetchall()

    total = totals["total"]
    heard = totals["heard"]
    return {
        "total": total,
        "heard": heard,
        "unheard": total - heard,
        "rated": totals["rated"],
        "average_rating": round(totals["average_rating"], 2) if totals["average_rating"] is not None else None,
        "percent_heard": round(heard / total * 100, 1) if total else 0.0,
        "by_decade": [
            {"decade": f"{row['decade']}s", "total": row["total"], "heard": row["heard"]}
            for row in decades
        ],
        "by_rating": {f"{row['rating']:g}": row["count"] for row in ratings},
    }


# ------------------------------------------------------------------ settings


def get_setting(key: str) -> str | None:
    """Read a JSON blob from the settings table."""
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(key: str, value: str) -> None:
    """Write a JSON blob to the settings table."""
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )
