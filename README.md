# 1001 Albums

A small self-hosted companion app for working through *1001 Albums You Must Hear Before You Die*.

Browse the full list (1,101 albums across all editions of the book, each with a Spotify link),
mark what you have heard, rate albums in half-star steps, keep notes, and track your progress.
Built with FastAPI + SQLite + vanilla JavaScript — no build step, no Node, no external services
required at runtime.

Runs either as a **Home Assistant App (add-on)** with Ingress, or standalone with Docker Compose.
When installed in Home Assistant it automatically connects to **Music Assistant**: one click plays
an album on your speakers, and albums are marked as heard in the background once you listened
to them — no tokens or settings needed.

## Features

- **Full catalogue**: 1,101 albums with artist, year, genres, styles, Spotify link and cover art.
- **Heard tracking**: mark albums heard/unheard, with the date you first marked them heard.
- **Automatic heard detection**: in Home Assistant, the app watches your Music Assistant players
  and marks an album as heard once ~80 % of its tracks were played (tracks count at 80 % of
  their duration). Albums already marked manually keep their original date/source.
- **Play in Music Assistant**: start any album on one of your MA players right from the album page.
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
- The add-on declares `homeassistant_api: true`; Supervisor then injects a token automatically
  and the app talks to Home Assistant Core (`http://supervisor/core/api`). There is nothing to
  configure — no Music Assistant token, no URL, no settings page.

### Music Assistant integration

When the Home Assistant Music Assistant integration is set up with at least one player:

- **Play** — the album page shows *Play in Music Assistant*. The app calls the
  `music_assistant.play_media` action with `spotify://album/<id>` on the selected player. With
  one player there is no picker; with several, the picker remembers your last choice in the
  browser (purely a UI preference, stored locally).
- **Auto-heard** — while an MA player is playing, a background task polls Home Assistant
  (default every 5 s, `HA_POLL_SECONDS`). It matches the playing album to the catalogue by
  album title (edition suffixes like "(Expanded Edition)" are ignored) and artist, counts a
  track once it reaches 80 % of its duration, and reads the album's total track count from the
  MA queue. When at least ~80 % of the tracks were played, the album is marked heard with
  source `auto`; the album page then shows "auto-detected".
- **No false positives from skips**: tracks skipped early are not counted; albums that cannot
  be matched to the catalogue or whose queue/track count cannot be read are simply not
  auto-marked — the manual toggle and rating still work.
- **Player discovery**: only available Music Assistant entities with `device_class: speaker`
  are offered (Music Assistant dashboard displays are `tv` and are ignored). Stale duplicate
  entities left in the Home Assistant entity registry are skipped: if valid duplicates share
  the same name, the canonical entity id without a numeric suffix (e.g. `..._5`) is kept and
  the ignored one is logged. Failures while listing players, starting playback or reading a
  queue are logged in the add-on log with Home Assistant's error message.
- The view catches up automatically when the app/tab regains focus (it re-fetches progress).
- Albums already marked heard keep their original date and source (`manual`, `rating` or `auto`).

Without Home Assistant (standalone Docker Compose), these features are disabled and the app
works as a checklist. For local development against a real Home Assistant you can set
`HA_API_URL` and `HA_TOKEN` (see Configuration).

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
   │                         ▲
   │                         └── background task (app/auto_heard.py): marks albums heard
   │
   └── Home Assistant Core REST API (app/ha.py, via Supervisor token in the HA App)
         ├── music_assistant.play_media   (Play button)
         ├── music_assistant.get_queue    (album track count)
         └── /states + template           (players, now-playing progress)
```

- `albums.json` is the read-only catalogue (public data) and ships with the app.
- Your personal state (heard date + source, rating, notes) lives only in `app.db` inside the
  data directory, created on first start. It is never committed to git.
- In the Home Assistant App the only outbound requests are to Home Assistant Core (and cover
  images are loaded by the browser from public CDNs). Standalone needs no network at all.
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
  `heard_source` (`manual`, `rating`, `auto` or `NULL`), `rating` (`0.5`–`5.0` or `NULL`),
  `notes`, `updated_at`.

In-flight listening progress (which tracks of a currently playing album were heard) is kept in
memory only, so a restart in the middle of an album starts counting that album from zero.

## API

All responses are JSON. Relative paths shown; prefix with the app base URL.

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `api/health` | Liveness probe: `{"status": "ok"}` |
| `GET` | `api/albums` | `{"albums": [...]}` — full catalogue with progress merged in |
| `GET` | `api/albums/{id}` | One album with progress |
| `PATCH` | `api/albums/{id}/progress` | Update `heard`, `rating` and/or `notes`; returns the updated album |
| `GET` | `api/stats` | Aggregate progress stats |
| `GET` | `api/ha/status` | `{"available": bool, "players": [{"entity_id", "name", "state"}]}` |
| `POST` | `api/albums/{id}/play` | Play the album in Music Assistant (body `{"player": "<entity_id>"}` optional with one player) |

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
  "heard_source": null,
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

`POST api/albums/{id}/play` returns `{"ok": true, "player": "...", "player_name": "..."}`.
Errors: `400` for albums not on Spotify, unknown or missing player (with multiple players),
`404` unknown album / no MA players, `502` Home Assistant error, `503` Home Assistant API not
available.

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

In the Home Assistant App everything is automatic — no options exist. The variables below are
for standalone runs / local development:

| Variable | Default | Description |
| --- | --- | --- |
| `DATA_DIR` | `1001_albums/data` | Directory for `app.db` (created if missing). Docker and the HA App use `/data`. |
| `ALBUMS_JSON` | `1001_albums/albums.json` | Path to the album catalogue. Docker uses `/app/albums.json`. |
| `HA_API_URL` | `http://supervisor/core/api` | Home Assistant Core API base URL (dev override). |
| `HA_TOKEN` | `$SUPERVISOR_TOKEN` | Home Assistant API token (dev override; the HA App gets the Supervisor token automatically). |
| `HA_POLL_SECONDS` | `5` | How often the auto-heard task polls Home Assistant. |

No secrets exist. `data.json` in the repository root is the original raw checklist and is not
used by the app (it is git-ignored).

## Project layout

```
.
├── repository.yaml        # Home Assistant App repository metadata
├── 1001_albums/           # the app (also the HA App / add-on folder)
│   ├── config.yaml        # HA App configuration (Ingress, panel, homeassistant_api)
│   ├── icon.png           # HA App store icon
│   ├── Dockerfile         # serves the app on port 8099
│   ├── requirements.txt   # fastapi, uvicorn, httpx
│   ├── albums.json        # album catalogue with Spotify links + cover URLs (public data)
│   └── app/
│       ├── main.py        # FastAPI app: API routes + static file serving
│       ├── database.py    # SQLite schema, seeding, progress updates, stats
│       ├── ha.py          # Home Assistant Core REST client (players, play, queue, states)
│       ├── auto_heard.py  # background album completion detection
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
  Old databases are migrated automatically (e.g. the `cover_url` and `heard_source` columns are
  added if missing).
- Auto-heard/play can be tested without Home Assistant by pointing `HA_API_URL` / `HA_TOKEN` at
  the Home Assistant REST endpoints (the app only uses `/template`, `/states` and
  `/services/music_assistant/{play_media,get_queue}`).

## Roadmap

- **Home Assistant sensors & notifications**: heard count, average rating, random unheard pick,
  "you finished album X — rate it?".
- **Optional playlist sync** (Unheard / Heard buckets) — waiting for Home Assistant's Music
  Assistant integration to expose an add-to-playlist action.

## Data sources

- Album list, Spotify IDs, metadata: [1001 Albums Generator](https://1001albumsgenerator.com)
  (all editions combined, fetched January 2027).
- Cover art URLs: Deezer CDN (bulk), Apple Music / Spotify CDNs (fallback via 1001 Albums Generator).
