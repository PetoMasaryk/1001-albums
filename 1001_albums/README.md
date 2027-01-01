# 1001 Albums

Checklist, half-star ratings and notes for *1001 Albums You Must Hear Before You Die* —
all 1,101 albums from every edition, with Spotify links and cover art.

- Opens in the Home Assistant sidebar (Ingress, no separate login).
- Filter by decade, heard/unheard, rating; search across artist, album and genres.
- Mark albums heard, rate them in half-star steps and keep notes.
- **Play in Music Assistant** right from the album page — no tokens, URLs or settings to enter.
- **Automatic heard detection**: while Music Assistant plays, the app watches your players and
  marks an album as heard once ~80 % of its tracks were played.
- All personal state stays in the app's `/data` directory and is included in Home Assistant backups.

Requires the Home Assistant Music Assistant integration with at least one player for playback and
automatic detection; everything else works without it.

Full documentation, API and development notes: <https://github.com/PetoMasaryk/1001-albums>
