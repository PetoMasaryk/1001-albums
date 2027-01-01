# 1001 Albums

A small self-hosted companion app for working through *1001 Albums You Must Hear Before You Die*.

Browse the full list (1,101 albums across all editions of the book, each with a Spotify link),
mark what you have heard, rate albums in half-star steps, keep notes, and track your progress.
Built with FastAPI + SQLite + vanilla JavaScript — no build step, no Node, no external services
required at runtime.

Runs either as a **Home Assistant App (add-on)** with Ingress, or standalone with Docker Compose.

## Features

- **Full catalogue**: 1,101 albums with artist, year, genres, styles, Spotify link and cover art.
- **Heard tracking**: mark albums heard/unheard, with the date you first marked them heard.
- **Ratings**: 0.5–5.0 stars in half-star steps (mouse, touch or keyboard). Rating an album
  automatically marks it heard; clearing the rating keeps the heard state.
- **Notes**: free-text notes per album, saved automatically.
- **Search & filters**: search across artist, album, year, genres and styles; filter by decade,
  heard state and minimum rating; sort by list order, rating, artist or year.
- **Progress header**: heard count, percentage and average rating; updates live.
- **Responsive UI** with light/dark theme, lazy-loaded covers and accessible controls.
- **Simple JSON API** (see below) that is ready to be consumed by Home Assistant.

## Install as a Home Assistant App

1. In Home Assistant go to **Settings → Apps → App store** (older versions: Settings → Add-ons → Add-on store).
2. Open the **⋮** menu (top right) → **Repositories**.
3. Add this repository URL: `https://github.com/PetoMasaryk/1001-albums`
4. Close the dialog; **1001 Albums** appears in the store. Install it and start it.
5. Open it from the Home Assistant sidebar (album icon).

Notes:

- Home Assistant Ingress handles login, so the app has no separate password. Do not expose the
  add-on port directly.
- State lives in the app's `/data` directory and is included in Home Assistant backups.
- The add-on is built locally by Home Assistant from this repository.

## Quick start with Docker Compose

```bash
docker compose up -d --build        # or: docker-compose up -d --build
```

Open <http://localhost:8088>.

State is stored in `./data/app.db` on the host. To use a different port, edit the port mapping
in `docker-compose.yml`.

## Without Docker

Requires Python 3.11+.

```bash
cd 1001_albums
python3 -m venv ../.venv
../.venv/bin/pip install -r requirements.txt
DATA_DIR=../data ../.venv/bin/uvicorn app.main:app --reload --port 8088
```

`albums.json` is picked up from the app folder automatically; `DATA_DIR` points at `./data`
in the repository root (already git-ignored).

## How it works

```
Browser (static SPA: index.html + app.js + styles.css)
   │  JSON over /api/...        cover images: direct from CDN URLs in albums.json
   ▼
FastAPI (app/main.py)  ──►  SQLite (DATA_DIR/app.db)
   │
   └── catalogue seeded from albums.json on every start
```

- `albums.json` is the read-only catalogue (public data) and ships with the app.
- Your personal state (heard date, rating, notes) lives only in `app.db` inside the data
  directory, which is created on first start. It is never committed to git.
- The app performs no outbound requests and needs no API keys or accounts.
- All frontend URLs are relative, so the app works when mounted under a path prefix
  (Home Assistant Ingress).

## Data

### `albums.json`

Array of 1,101 albums in book order. Fields per album:

| Field | Description |
| --- | --- |
| `id` | Catalogue number, 1…1101 (used everywhere in the API) |
| `album`, `artist`, `year` | Album metadata |
| `genres`, `styles` | Arrays of tags |
| `spotify_id`, `spotify_url` | Spotify album ID / link (`null` for the two albums not on Spotify) |
| `cover_url` | Album art URL (`null` if unavailable; the UI shows a placeholder) |
| `spotify_note` | Explanation when the album is not on Spotify |
| `source_url` | Album page on 1001albumsgenerator.com |

Cover art is hot-linked from public CDNs (Deezer, Spotify, Apple) and loaded lazily by the
browser; covers are not stored locally.

### `DATA_DIR/app.db`

SQLite database with two tables:

- `albums` — mirror of `albums.json`, upserted on every start (so updating `albums.json` and
  restarting refreshes metadata without touching progress).
- `progress` — one row per album you have interacted with: `heard_at` (ISO-8601 UTC or `NULL`),
  `rating` (`0.5`–`5.0` or `NULL`), `notes`, `updated_at`.

## API

All responses are JSON. Relative paths shown; prefix with the app base URL.

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `api/health` | Liveness probe: `{"status": "ok"}` |
| `GET` | `api/albums` | `{"albums": [...]}` — full catalogue with progress merged in |
| `GET` | `api/albums/{id}` | One album with progress |
| `PATCH` | `api/albums/{id}/progress` | Update `heard`, `rating` and/or `notes`; returns the updated album |
| `GET` | `api/stats` | Aggregate progress stats |

Album object (from `GET`/`PATCH`):

```json
{
  "id": 1,
  "album": "In The Wee Small Hours",
  "artist": "Frank Sinatra",
  "year": 1955,
  "decade": "1950s",
  "genres": ["jazz"],
  "styles": ["swing", "ballad", "vocal"],
  "spotify_id": "3GmwKB1tgPZgXeRJZSm9WX",
  "spotify_url": "https://open.spotify.com/album/3GmwKB1tgPZgXeRJZSm9WX",
  "cover_url": "https://cdn-images.dzcdn.net/images/cover/.../500x500-000000-80-0-0.jpg",
  "spotify_note": null,
  "source_url": "https://1001albumsgenerator.com/albums/...",
  "heard": false,
  "heard_at": null,
  "rating": null,
  "notes": ""
}
```

`PATCH api/albums/{id}/progress` accepts any subset of the following fields; omitted fields are
left unchanged:

```jsonc
{
  "heard": true,        // bool; sets/clears heard_at (the original date is kept when still heard)
  "rating": 4.5,        // 0.5–5.0 in 0.5 steps, or null to clear; setting a rating marks it heard
  "notes": "Great…"     // string (max 10,000 chars) or null to clear
}
```

Invalid values return `422`; unknown album ids return `404`.

`GET api/stats` example:

```json
{
  "total": 1101,
  "heard": 1,
  "unheard": 1100,
  "rated": 1,
  "average_rating": 4.5,
  "percent_heard": 0.1,
  "by_decade": [{"decade": "1950s", "total": 24, "heard": 0}, "..."],
  "by_rating": {"4.5": 1}
}
```

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `DATA_DIR` | `1001_albums/data` | Directory for `app.db` (created if missing). Docker and the HA App use `/data`. |
| `ALBUMS_JSON` | `1001_albums/albums.json` | Path to the album catalogue. Docker uses `/app/albums.json`. |

No secrets exist. `data.json` in the repository root is the original raw checklist and is not
used by the app (it is git-ignored).

## Project layout

```
.
├── repository.yaml        # Home Assistant App repository metadata
├── 1001_albums/           # the app (also the HA App / add-on folder)
│   ├── config.yaml        # HA App configuration (Ingress, panel, options)
│   ├── icon.png           # HA App store icon
│   ├── Dockerfile         # serves the app on port 8099
│   ├── requirements.txt   # fastapi, uvicorn
│   ├── albums.json        # album catalogue with Spotify links + cover URLs (public data)
│   └── app/
│       ├── main.py        # FastAPI app: API routes + static file serving
│       ├── database.py    # SQLite schema, seeding, progress updates, stats
│       └── static/        # index.html, styles.css, app.js, favicon.svg (no build step)
├── data/                  # runtime state for Docker Compose (git-ignored): app.db
├── docker-compose.yml     # standalone deployment
└── README.md
```

## Development notes

- Run the API/UI locally with `uvicorn` from `1001_albums/` (see above).
- There is no frontend build: edit `app/static/*` and reload the browser.
- The UI filters and sorts the catalogue client-side after one `GET api/albums` call.
- Updating `albums.json` and restarting the app refreshes metadata while preserving progress.
  Old databases are migrated automatically (e.g. the `cover_url` column is added if missing).

## Roadmap

- **Music Assistant**: play albums in MA and keep Spotify playlists in sync
  (Unheard / Heard / rating buckets) via the MA API.
- **Home Assistant sensors & notifications**: heard count, average rating, random unheard pick,
  "you finished album X — rate it?".
- **Auto-heard**: detect albums played in MA and suggest marking them heard.

## Data sources

- Album list, Spotify IDs, metadata: [1001 Albums Generator](https://1001albumsgenerator.com)
  (all editions combined, fetched January 2027).
- Cover art URLs: Deezer CDN (bulk), Apple Music / Spotify CDNs (fallback via 1001 Albums Generator).
