# 1001 Albums

Checklist, half-star ratings and notes for *1001 Albums You Must Hear Before You Die* —
all 1,101 albums from every edition, with Spotify links and cover art.

- Opens in the Home Assistant sidebar (Ingress, no separate login).
- Filter by decade, heard/unheard, rating; search across artist, album and genres.
- Mark albums heard, rate them in half-star steps and keep notes.
- **Play in Music Assistant** right from the album page — no tokens, URLs or settings to enter.
- **Play on this phone** on phones/tablets: opens the Music Assistant app and plays the album
  on its local player.
- **Automatic heard detection**: while Music Assistant plays, the app watches your players and
  marks an album as heard once ~80 % of its tracks were played.
- **Music Assistant playlists** (optional, one-time token in the app configuration): keeps
  `1001 Albums – Unheard` and `1001 Albums – Heard` in sync inside Music Assistant, so you can
  play the list directly in the Music Assistant app on the phone's local player or any speakers.
- All personal state stays in the app's `/data` directory and is included in Home Assistant backups.

Requires the Home Assistant Music Assistant integration with at least one player for playback and
automatic detection; everything else works without it.

Full documentation, API and development notes: <https://github.com/PetoMasaryk/1001-albums>
