# 1001 Albums

A small self-hosted companion app for working through *1001 Albums You Must Hear Before You Die*.

Browse the full list (1,101 albums across all editions of the book, each with a Spotify link),
mark what you have heard, rate albums in half-star steps, keep notes, and track your progress.
Built with FastAPI + SQLite + vanilla JavaScript — no build step, no Node, no external services
required at runtime.

Runs either as a **Home Assistant App (add-on)** with Ingress, or standalone with Docker Compose.
In Home Assistant it connects to **Music Assistant** automatically: one click plays an album on
your speakers or the phone's local player, albums are marked as heard in the background once you
listened to them, and two **Music Assistant playlists** (`1001 Albums – Unheard` and
`1001 Albums – Heard`) are kept in sync so the list is directly playable inside the Music
Assistant apps.

## Features

- **Full catalogue**: 1,101 albums with artist, year, genres, styles, Spotify link and cover art.
- **Heard tracking**: mark albums heard/unheard, with the date you first marked them heard.
- **Automatic heard detection**: in Home Assistant, the app watches your Music Assistant players
  and marks an album as heard once ~80 % of its tracks were played (tracks count at 80 % of
  their duration). Albums already marked manually keep their original date/source.
- **Play in Music Assistant**: start any album on one of your MA players right from the album page.
- **Play on this phone**: on phones/tablets a link opens the Music Assistant mobile app and plays
  the album on its built-in local player (`musicassistant://app/play?...&player=local`).
- **Music Assistant playlists** (optional, needs a Music Assistant token): two native MA
  playlists — `1001 Albums – Unheard` and `1001 Albums – Heard` — stay in sync with your
  progress, so you can browse and play the list directly in the Music Assistant app on any
  player (phone local player, speakers, …).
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
- The add-on declares `homeassistant_api: true` and `hassio_api: true`; Supervisor then injects
  a token automatically and the app talks to Home Assistant Core (`http://supervisor/core/api`)
  and can discover the Music Assistant add-on. The Home Assistant side needs no configuration.

### Music Assistant integration (automatic)

When the Home Assistant Music Assistant integration is set up with at least one player:

- **Play** — the album page shows *Play in Music Assistant*. The app calls the
  `music_assistant.play_media` action with `spotify://album/<id>` on the selected player. With
  one player there is no picker; with several, the picker remembers your last choice in the
  browser. The player list refreshes whenever the album dialog opens, so ephemeral players
  (phone local player, web player) show up when they become available.
- **Player discovery** only lists available Music Assistant entities with
  `device_class: speaker` (Music Assistant dashboard displays are `tv` and are ignored). Stale
  duplicate entities are skipped: if valid duplicates share the same name, the canonical entity
  id without a numeric suffix is kept and the ignored one is logged. Failures while listing
  players, starting playback or reading a queue are logged with Home Assistant's error message.
- **Auto-heard** — while an MA player is playing, a background task polls Home Assistant
  (default every 5 s, `HA_POLL_SECONDS`). It matches the playing album to the catalogue by
  album title (edition suffixes like "(Expanded Edition)" are ignored) and artist, counts a
  track once it reaches 80 % of its duration, and reads the album's total track count from the
  MA queue. When at least ~80 % of the tracks were played, the album is marked heard with
  source `auto`; the album page then shows "auto-detected".
- **No false positives from skips**: tracks skipped early are not counted; albums that cannot
  be matched to the catalogue or whose queue/track count cannot be read are simply not
  auto-marked — the manual toggle and rating still work.
- The view catches up automatically when the app/tab regains focus (it re-fetches progress).
- Albums already marked heard keep their original date and source (`manual`, `rating` or `auto`).

### Music Assistant playlists (optional, one-time token)

To get the list into the Music Assistant apps as native playlists:

1. In Music Assistant create a long-lived access token: **Settings → Profile → Long-lived access
   tokens**.
2. In Home Assistant open the add-on: **Settings → Apps → 1001 Albums → Configuration**.
   - `ma_token`: paste the token (masked field).
   - `ma_url`: leave empty to auto-detect the Music Assistant add-on via Supervisor. If discovery
     is not possible the app falls back to the official Music Assistant add-on's internal address
     (`http://d5369777-music-assistant:8095`); set `ma_url` if your Music Assistant runs elsewhere
     (for example `http://homeassistant.local:8095`).
3. Save (Home Assistant restarts the add-on). The log then shows
   `Music Assistant playlist sync enabled: 1001 Albums – Unheard / 1001 Albums – Heard`.

What happens then:

- The app finds or creates the two Music Assistant library playlists (Music Assistant's built-in
  provider, so they appear in the Music Assistant apps under Playlists and can be played on any
  MA player, including the phone's local player).
- Every album available on Spotify goes into `1001 Albums – Unheard`; when it becomes heard
  (manually, by rating, or automatically) its tracks are moved to `1001 Albums – Heard`. Un-hearing
  moves them back. The two albums that are not on Spotify stay out of the playlists.
- Adding is fast: albums are passed to Music Assistant as album URIs in batches of 25 and Music
  Assistant expands them into tracks in its own background tasks (watch the playlist fill up in
  the Music Assistant app). The album dialog shows `syncing x/y albums…` while a sync pass runs.
  Track lists are only resolved through Music Assistant (and cached in SQLite) when an album has
  to be removed from a playlist again; later syncs only move the albums that changed.
- If Music Assistant is temporarily unreachable or Spotify is unavailable, changes stay pending
  and are retried automatically; the album dialog shows a "sync problem — …" line and the
  add-on log contains the Music Assistant error.
- The playlists are managed by the app — manual edits may be overwritten on the next change.
  Deleting a playlist is fine: it is recreated on the next sync (empty at first, then refilled
  from the current heard state on following syncs as albums change).

Without a Music Assistant token, the playlist sync is skipped and the app logs why; everything
else keeps working.

Without Home Assistant (standalone Docker Compose), the Home Assistant and Music Assistant
features are disabled and the app works as a checklist. For local development you can set the
environment variables below.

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
   │                         ├── auto_heard.py: marks albums heard from MA playback
   │                         └── ma_playlists.py: syncs Unheard/Heard MA playlists
   │
   ├── Home Assistant Core REST API (app/ha.py, via Supervisor token in the HA App)
   │     ├── music_assistant.play_media   (Play button)
   │     ├── music_assistant.get_queue    (album track count)
   │     └── /states + template           (players, now-playing progress)
   │
   └── Music Assistant websocket API (app/ma.py, optional token)
         ├── music/albums/album_tracks            (resolve + cache album tracks)
         ├── music/playlists/create_playlist      (ensure Unheard/Heard playlists)
         ├── music/playlists/playlist_tracks      (current playlist contents)
         ├── music/playlists/add_playlist_tracks
         └── music/playlists/remove_playlist_tracks
```

- `albums.json` is the read-only catalogue (public data) and ships with the app.
- Your personal state (heard date + source, rating, notes) lives only in `app.db` inside the
  data directory, created on first start. It is never committed to git.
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

SQLite database with four tables:

- `albums` — mirror of `albums.json`, upserted on every start (so updating `albums.json` and
  restarting refreshes metadata without touching progress).
- `progress` — one row per album you have interacted with: `heard_at` (ISO-8601 UTC or `NULL`),
  `heard_source` (`manual`, `rating`, `auto` or `NULL`), `rating` (`0.5`–`5.0` or `NULL`),
  `notes`, `updated_at`.
- `playlist_state` — last Music Assistant playlist bucket (`unheard` / `heard`) an album was
  synced to; albums whose heard state differs are the pending sync work.
- `album_tracks` — cached track URIs per album, resolved lazily through Music Assistant when an
  album is removed from a playlist.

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
| `GET` | `api/ma/status` | Playlist sync status: `configured`, `pending`, `last_sync`, `last_error`, playlist names |
| `POST` | `api/ma/sync` | Ask the background worker to run a playlist sync immediately |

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

`GET api/ma/status` example:

```json
{
  "configured": true,
  "unheard_playlist": "1001 Albums – Unheard",
  "heard_playlist": "1001 Albums – Heard",
  "pending": 0,
  "last_sync": "2027-01-01T18:00:00+00:00",
  "last_error": null,
  "phase": null,
  "total": 0,
  "done": 0
}
```

`phase` (`removing` / `adding` / `null`), `total` and `done` show live progress while a sync
pass is running; `pending` counts albums whose heard state differs from their synced playlist.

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

In the Home Assistant App the only options are the optional Music Assistant fields
(`ma_token`, `ma_url`) described above. Environment variables are for standalone runs / local
development:

| Variable | Default | Description |
| --- | --- | --- |
| `DATA_DIR` | `1001_albums/data` | Directory for `app.db` (created if missing). Docker and the HA App use `/data`. |
| `ALBUMS_JSON` | `1001_albums/albums.json` | Path to the album catalogue. Docker uses `/app/albums.json`. |
| `HA_API_URL` | `http://supervisor/core/api` | Home Assistant Core API base URL (dev override). |
| `HA_TOKEN` | `$SUPERVISOR_TOKEN` | Home Assistant API token (dev override; the HA App gets the Supervisor token automatically). |
| `HA_POLL_SECONDS` | `5` | How often the auto-heard task polls Home Assistant. |
| `MA_URL` | add-on option `ma_url`, else Supervisor discovery | Music Assistant base URL (dev override). |
| `MA_TOKEN` | add-on option `ma_token` | Music Assistant long-lived token; when empty the playlist sync is disabled. |
| `MA_SYNC_RETRY_SECONDS` | `60` | Retry interval while playlist changes are pending. |
| `MA_SYNC_IDLE_SECONDS` | `600` | Re-check interval when nothing is pending. |
| `OPTIONS_PATH` | `/data/options.json` | Where add-on options are read from (dev override). |
| `SUPERVISOR_URL` | `http://supervisor` | Supervisor API base URL used for auto-discovery (dev override). |

No secrets exist in the repository. `data.json` in the repository root is the original raw
checklist and is not used by the app (it is git-ignored).

## Project layout

```
.
├── repository.yaml        # Home Assistant App repository metadata
├── 1001_albums/           # the app (also the HA App / add-on folder)
│   ├── config.yaml        # HA App configuration (Ingress, panel, homeassistant_api, options)
│   ├── icon.png           # HA App store icon
│   ├── Dockerfile         # serves the app on port 8099
│   ├── requirements.txt   # fastapi, uvicorn, httpx, websockets
│   ├── albums.json        # album catalogue with Spotify links + cover URLs (public data)
│   └── app/
│       ├── main.py        # FastAPI app: API routes + static file serving
│       ├── database.py    # SQLite schema, seeding, progress updates, stats, playlist state
│       ├── ha.py          # Home Assistant Core REST client (players, play, queue, states)
│       ├── auto_heard.py  # background album completion detection (via Home Assistant)
│       ├── ma.py          # Music Assistant websocket client + config/discovery
│       ├── ma_playlists.py# background sync of the Unheard/Heard Music Assistant playlists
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
  Old databases are migrated automatically (`cover_url` and `heard_source` columns; the new
  playlist tables are created if missing).
- Auto-heard/play can be tested without Home Assistant by pointing `HA_API_URL` / `HA_TOKEN` at
  the Home Assistant REST endpoints (the app only uses `/template`, `/states` and
  `/services/music_assistant/{play_media,get_queue}`).
- Playlist sync can be tested against the Music Assistant websocket API; the app only uses the
  `auth`, `music/albums/album_tracks` and `music/playlists/*` commands listed in *How it works*.
  Albums are added as album URIs (`spotify://album/<id>`) and expanded server-side by Music
  Assistant; track URIs are only fetched for albums that leave a playlist.

## Roadmap

- **Home Assistant sensors & notifications**: heard count, average rating, random unheard pick,
  "you finished album X — rate it?".
- Optional rating buckets for the Music Assistant playlists (e.g. 5-star playlist).

## Data sources

- Album list, Spotify IDs, metadata: [1001 Albums Generator](https://1001albumsgenerator.com)
  (all editions combined, fetched January 2027).
- Cover art URLs: Deezer CDN (bulk), Apple Music / Spotify CDNs (fallback via 1001 Albums Generator).
