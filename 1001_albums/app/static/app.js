'use strict';

/*
 * 1001 Albums companion – frontend.
 *
 * Plain vanilla JS, no build step. All URLs are relative so the app also works
 * behind a path prefix (Home Assistant Ingress). The backend is the source of
 * truth; this file fetches the catalogue once and then filters/sorts in memory.
 */

(() => {
  // ------------------------------------------------------------------ state

  const state = {
    albums: [],
    filters: { search: '', decade: 'all', heard: 'all', rating: 'all', sort: 'list' },
    currentId: null,
    notesTimer: null,
    notesDirty: false,
    notesStatusTimer: null,
    failedCovers: new Set(),
    ha: { available: false, players: [] }, // Home Assistant / Music Assistant status
    nowPlaying: null,
    playPending: false,
  };

  const els = {};
  const elementIds = [
    'heard-count', 'total-count', 'heard-percent', 'average-rating', 'progressbar', 'progress-fill',
    'search', 'heard-filter', 'rating-filter', 'sort', 'decade-chips', 'results-info', 'grid',
    'empty-state', 'detail', 'detail-close', 'detail-cover-img', 'detail-meta', 'detail-title',
    'detail-artist', 'detail-tags', 'detail-spotify', 'detail-spotify-note', 'detail-play',
    'detail-play-phone', 'player-select', 'stars', 'stars-base', 'stars-fill', 'rating-value',
    'rating-clear', 'heard-toggle', 'heard-label', 'heard-date', 'notes', 'notes-status',
    'now-playing', 'now-playing-open', 'now-playing-img', 'now-playing-title', 'now-playing-sub',
    'now-playing-state', 'now-playing-fill', 'now-playing-time', 'card-template',
  ];
  for (const id of elementIds) els[id] = document.getElementById(id);

  const STAR_PATH = 'M12 2.6l2.9 5.9 6.5.95-4.7 4.58 1.1 6.47L12 17.45 6.2 20.5l1.1-6.47L2.6 9.45l6.5-.95L12 2.6z';
  const PLAYER_STORAGE_KEY = '1001-albums:player';
  const IS_MOBILE = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent || '');

  // ---------------------------------------------------------------- helpers

  function formatRating(value) {
    return Number.isInteger(value) ? String(value) : value.toFixed(1);
  }

  function formatDate(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    return date.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
  }

  function currentAlbum() {
    return state.albums.find((album) => album.id === state.currentId) || null;
  }

  function storeAlbum(updated) {
    const index = state.albums.findIndex((album) => album.id === updated.id);
    if (index !== -1) state.albums[index] = updated;
  }

  /** fetch() wrapper with JSON handling and readable errors. */
  async function api(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: options.body ? { 'Content-Type': 'application/json' } : undefined,
    });
    if (!response.ok) {
      let detail = response.statusText;
      try {
        const body = await response.json();
        if (body && body.detail) detail = body.detail;
      } catch (_) {
        /* not JSON – keep the status text */
      }
      throw new Error(typeof detail === 'string' ? detail : 'Request failed');
    }
    return response.json();
  }

  let toastTimer = null;
  function toast(message) {
    let node = document.getElementById('toast');
    if (!node) {
      node = document.createElement('div');
      node.id = 'toast';
      node.className = 'toast';
      node.setAttribute('role', 'status');
      document.body.appendChild(node);
    }
    node.textContent = message;
    node.classList.add('is-visible');
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => node.classList.remove('is-visible'), 3200);
  }

  // ---------------------------------------------------------------- header

  function updateHeader() {
    const total = state.albums.length;
    const heard = state.albums.filter((album) => album.heard).length;
    const rated = state.albums.filter((album) => album.rating != null);
    const average = rated.length
      ? rated.reduce((sum, album) => sum + album.rating, 0) / rated.length
      : null;
    const percent = total ? (heard / total) * 100 : 0;

    els['heard-count'].textContent = String(heard);
    els['total-count'].textContent = String(total);
    els['heard-percent'].textContent = `${Math.round(percent * 10) / 10} % heard`;
    els['progress-fill'].style.width = `${percent}%`;
    els['progressbar'].setAttribute('aria-valuenow', String(Math.round(percent)));

    const averageEl = els['average-rating'];
    if (average != null) {
      averageEl.textContent = `· avg ★ ${average.toFixed(1)} (${rated.length} rated)`;
      averageEl.hidden = false;
    } else {
      averageEl.hidden = true;
    }
  }

  // ------------------------------------------------------------- filtering

  function renderDecadeChips() {
    const decades = [...new Set(state.albums.map((album) => album.decade))].sort();
    els['decade-chips'].innerHTML = '';
    for (const [value, label] of [['all', 'All decades'], ...decades.map((decade) => [decade, decade])]) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'chip';
      button.dataset.decade = value;
      button.textContent = label;
      els['decade-chips'].appendChild(button);
    }
    syncDecadeChips();
  }

  function syncDecadeChips() {
    for (const chip of els['decade-chips'].querySelectorAll('.chip')) {
      const active = chip.dataset.decade === state.filters.decade;
      chip.classList.toggle('is-active', active);
      chip.setAttribute('aria-pressed', String(active));
    }
  }

  /** Whether an album passes the current search and filter settings (sorting excluded). */
  function matchesFilters(album) {
    const { search, decade, heard, rating } = state.filters;
    if (decade !== 'all' && album.decade !== decade) return false;
    if (heard === 'heard' && !album.heard) return false;
    if (heard === 'unheard' && album.heard) return false;
    if (rating === 'unrated') {
      if (album.rating != null) return false;
    } else if (rating !== 'all') {
      if (album.rating == null || album.rating < Number(rating)) return false;
    }
    const query = search.trim().toLowerCase();
    if (query) {
      const haystack = `${album.artist} ${album.album} ${album.year} ${album.genres.join(' ')} ${album.styles.join(' ')}`.toLowerCase();
      if (!haystack.includes(query)) return false;
    }
    return true;
  }

  function filteredAlbums() {
    const list = state.albums.filter(matchesFilters);
    switch (state.filters.sort) {
      case 'rating':
        return [...list].sort((a, b) => (b.rating ?? -1) - (a.rating ?? -1) || a.id - b.id);
      case 'artist':
        return [...list].sort(
          (a, b) => a.artist.localeCompare(b.artist, undefined, { sensitivity: 'base' }) ||
            a.year - b.year || a.id - b.id,
        );
      case 'year':
        return [...list].sort((a, b) => a.year - b.year || a.id - b.id);
      default:
        return list; // catalogue ("list") order: state.albums is already sorted by id
    }
  }

  function applyFilters() {
    renderGrid(filteredAlbums());
  }

  // ------------------------------------------------------------------ grid

  function cardLabel(album) {
    return `${album.album} by ${album.artist}${album.heard ? ', heard' : ''}` +
      `${album.rating != null ? `, rated ${formatRating(album.rating)} of 5` : ''}`;
  }

  /** Update the parts of a card that reflect progress (leaves the cover image alone). */
  function refreshCard(card, album) {
    card.classList.toggle('is-heard', album.heard);
    card.setAttribute('aria-label', cardLabel(album));
    card.querySelector('.card__title').textContent = album.album;
    card.querySelector('.card__artist').textContent = `${album.artist} · ${album.year}`;
    const ratingEl = card.querySelector('.card__rating');
    if (album.rating != null) {
      ratingEl.hidden = false;
      ratingEl.textContent = `★ ${formatRating(album.rating)}`;
    } else {
      ratingEl.hidden = true;
    }
  }

  // Covers are loaded lazily through an IntersectionObserver so only the cards near
  // the viewport request images; this keeps first load fast and gentle on the backend.
  let coverObserver = null;

  function loadCover(img) {
    const id = Number(img.closest('.card').dataset.id);
    const album = state.albums.find((item) => item.id === id);
    if (!album || !album.cover_url || state.failedCovers.has(id)) {
      img.remove();
      return;
    }
    img.addEventListener('load', () => img.classList.add('is-loaded'), { once: true });
    img.addEventListener('error', () => {
      state.failedCovers.add(id);
      img.remove();
    }, { once: true });
    img.src = album.cover_url;
  }

  function buildCard(album) {
    const card = els['card-template'].content.firstElementChild.cloneNode(true);
    card.dataset.id = String(album.id);
    refreshCard(card, album);

    const img = card.querySelector('.card__img');
    if (album.cover_url && !state.failedCovers.has(album.id)) {
      coverObserver.observe(img);
    } else {
      img.remove();
    }
    return card;
  }

  function renderGrid(list) {
    const grid = els.grid;
    if (coverObserver) coverObserver.disconnect();
    coverObserver = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        coverObserver.unobserve(entry.target);
        loadCover(entry.target);
      }
    }, { rootMargin: '400px 0px' });
    grid.innerHTML = '';
    if (!list.length) {
      updateResultsInfo(0);
      return;
    }
    const fragment = document.createDocumentFragment();
    for (const album of list) fragment.appendChild(buildCard(album));
    grid.appendChild(fragment);
    updateResultsInfo(list.length);
  }

  function updateResultsInfo(count) {
    els['empty-state'].hidden = count > 0;
    els['results-info'].textContent = count === 0
      ? ''
      : count === state.albums.length
        ? `All ${count} albums`
        : `${count} of ${state.albums.length} albums`;
  }

  /** Reflect a changed album in the grid without re-rendering all 1101 cards. */
  function updateCard(album) {
    const card = els.grid.querySelector(`.card[data-id="${album.id}"]`);
    const visible = matchesFilters(album);
    if (card && !visible) {
      card.remove();
    } else if (card) {
      refreshCard(card, album);
    } else if (visible) {
      // The album just became visible (e.g. un-marked as heard in the "Unheard" view).
      applyFilters();
      return;
    }
    if (card || visible) updateResultsInfo(els.grid.children.length);
  }

  // ---------------------------------------------------------------- rating

  function starRow() {
    return Array.from({ length: 5 }, () =>
      `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${STAR_PATH}"/></svg>`,
    ).join('');
  }

  function buildStars() {
    els['stars-base'].innerHTML = starRow();
    els['stars-fill'].innerHTML = starRow();
  }

  function setStarsVisual(value) {
    els['stars-fill'].style.width = value ? `${(value / 5) * 100}%` : '0%';
    els['rating-value'].textContent = value ? `${formatRating(value)} / 5` : 'Not rated';
    els['stars'].setAttribute('aria-valuenow', String(value || 0));
    els['rating-clear'].hidden = value == null;
  }

  /** Convert a pointer position over the star row into a half-star value. */
  function ratingFromPointer(event) {
    const rect = els.stars.getBoundingClientRect();
    const fraction = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    return Math.min(5, Math.max(0.5, Math.ceil(fraction * 10) / 2));
  }

  async function setRating(value) {
    if (state.currentId == null) return;
    await patchProgress(state.currentId, { rating: value });
  }

  // --------------------------------------------------------------- progress

  /** PATCH progress and refresh header, grid and (when open) the detail view. */
  async function patchProgress(id, changes) {
    try {
      const updated = await api(`api/albums/${id}/progress`, {
        method: 'PATCH',
        body: JSON.stringify(changes),
      });
      storeAlbum(updated);
      updateHeader();
      if (state.filters.sort === 'rating') {
        applyFilters(); // rating changed, so the order may have changed
      } else {
        updateCard(updated);
      }
      if (state.currentId === id) renderDetail(updated);
      return updated;
    } catch (error) {
      toast(error.message || 'Could not save changes');
      return null;
    }
  }

  // ----------------------------------------------------------------- notes

  function setNotesStatus(text, transient = false) {
    window.clearTimeout(state.notesStatusTimer);
    els['notes-status'].textContent = text;
    if (transient && text) {
      state.notesStatusTimer = window.setTimeout(() => {
        if (els['notes-status'].textContent === text) els['notes-status'].textContent = '';
      }, 1800);
    }
  }

  async function flushNotes() {
    if (!state.notesDirty || state.currentId == null) return;
    const id = state.currentId;
    const notes = els.notes.value;
    window.clearTimeout(state.notesTimer);
    state.notesDirty = false;
    try {
      const updated = await api(`api/albums/${id}/progress`, {
        method: 'PATCH',
        body: JSON.stringify({ notes }),
      });
      storeAlbum(updated);
      if (state.currentId === id && !state.notesDirty) setNotesStatus('Saved', true);
    } catch (error) {
      state.notesDirty = true;
      setNotesStatus('Not saved');
      toast(error.message || 'Could not save notes');
    }
  }

  // ---------------------------------------------------------------- detail

  /** Fill every static detail field (not the notes textarea) for an album. */
  function renderDetail(album) {
    els['detail-meta'].textContent = `${album.year} · ${album.decade}`;
    els['detail-title'].textContent = album.album;
    els['detail-artist'].textContent = album.artist;

    els['detail-tags'].innerHTML = '';
    for (const tag of [...album.genres, ...album.styles]) {
      const item = document.createElement('li');
      item.textContent = tag;
      els['detail-tags'].appendChild(item);
    }

    if (album.spotify_url) {
      els['detail-spotify'].href = album.spotify_url;
      els['detail-spotify'].hidden = false;
      els['detail-spotify-note'].hidden = true;
    } else {
      els['detail-spotify'].hidden = true;
      els['detail-spotify'].removeAttribute('href');
      els['detail-spotify-note'].hidden = false;
      els['detail-spotify-note'].textContent = 'Not available on Spotify';
    }

    const cover = els['detail-cover-img'];
    const coverUrl = album.cover_url;
    if (coverUrl && !state.failedCovers.has(album.id)) {
      if (cover.getAttribute('src') !== coverUrl) {
        cover.classList.remove('is-loaded');
        cover.onload = () => cover.classList.add('is-loaded');
        cover.onerror = () => {
          state.failedCovers.add(album.id);
          cover.hidden = true;
        };
        cover.hidden = false;
        cover.alt = `${album.album} cover`;
        cover.src = coverUrl;
      }
    } else {
      cover.hidden = true;
      cover.removeAttribute('src');
    }

    els['heard-toggle'].classList.toggle('is-on', album.heard);
    els['heard-toggle'].setAttribute('aria-pressed', String(album.heard));
    els['heard-label'].textContent = album.heard ? 'Heard' : 'Mark as heard';
    let heardDate = '';
    if (album.heard && album.heard_at) {
      heardDate = `since ${formatDate(album.heard_at)}`;
      if (album.heard_source === 'auto') heardDate += ' · auto-detected';
    }
    els['heard-date'].textContent = heardDate;

    renderPlayControls(album);
    setStarsVisual(album.rating);
  }

  // ------------------------------------------------------- play in Music Assistant

  let lastRefresh = 0;

  /**
   * Re-fetch the catalogue and progress from the backend. Auto-heard detection runs in
   * the background on the server, so the view catches up when the app regains focus.
   */
  async function refreshAlbums() {
    try {
      const data = await api('api/albums');
      state.albums = data.albums;
      updateHeader();
      applyFilters();
      if (state.currentId != null) {
        const album = currentAlbum();
        if (album) renderDetail(album);
      }
    } catch (_) {
      /* keep the current view when a background refresh fails */
    }
  }

  function refreshOnFocus() {
    if (document.visibilityState === 'hidden') return;
    const now = Date.now();
    if (now - lastRefresh < 5000) return;
    lastRefresh = now;
    refreshAlbums();
    refreshHaStatusInBackground();
    loadNowPlaying();
  }

  /** Load Home Assistant / Music Assistant availability and player list. */
  async function loadHaStatus() {
    try {
      const data = await api('api/ha/status');
      state.ha = {
        available: Boolean(data.available),
        players: Array.isArray(data.players) ? data.players : [],
      };
    } catch (_) {
      state.ha = { available: false, players: [] };
    }
  }

  /** Refresh Home Assistant players in the background (players come and go). */
  function refreshHaStatusInBackground() {
    loadHaStatus().then(() => {
      if (state.currentId == null) return;
      const album = currentAlbum();
      if (album) renderPlayControls(album);
    });
  }

  // ------------------------------------------------------------- now playing

  function formatClock(seconds) {
    if (seconds == null || Number.isNaN(Number(seconds))) return '';
    const total = Math.max(0, Math.floor(Number(seconds)));
    return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
  }

  async function loadNowPlaying() {
    try {
      state.nowPlaying = await api('api/now-playing');
      renderNowPlaying();
    } catch (_) {
      /* keep the last now-playing view when a poll fails */
    }
  }

  function renderNowPlaying() {
    const data = state.nowPlaying;
    const bar = els['now-playing'];
    if (!data || !data.configured || !data.media || (!data.active && !data.player)) {
      bar.hidden = true;
      return;
    }
    const album = data.album;
    const media = data.media || {};
    const playerName = (data.player && data.player.name) || '';
    const stateValue = data.state || 'stopped';

    els['now-playing-title'].textContent = album
      ? album.album
      : (media.album_name || media.title || 'Unknown album');
    const parts = [];
    if (album) parts.push(album.artist);
    else if (media.artist) parts.push(media.artist);
    if (media.title) parts.push(media.title);
    els['now-playing-sub'].textContent = parts.join(' · ');

    const img = els['now-playing-img'];
    if (album && album.cover_url && !state.failedCovers.has(album.id)) {
      img.onload = () => { img.hidden = false; };
      img.onerror = () => { img.hidden = true; };
      if (img.getAttribute('src') !== album.cover_url) {
        img.hidden = true;
        img.src = album.cover_url;
      }
    } else {
      img.hidden = true;
      img.removeAttribute('src');
    }

    const open = els['now-playing-open'];
    if (album) {
      open.classList.remove('is-static');
      open.dataset.albumId = String(album.id);
      open.title = 'Open album';
      open.setAttribute('aria-label', `Open ${album.album} by ${album.artist}`);
    } else {
      open.classList.add('is-static');
      delete open.dataset.albumId;
      open.removeAttribute('title');
      open.removeAttribute('aria-label');
    }

    const labels = { playing: 'Playing', paused: 'Paused', stopped: 'Stopped' };
    let stateText = labels[stateValue] || stateValue;
    if (playerName) stateText += ` · ${playerName}`;
    els['now-playing-state'].textContent = stateText;

    const duration = media.duration;
    const elapsed = media.elapsed != null ? media.elapsed : media.position;
    const pct = duration && elapsed != null ? Math.min(100, Math.max(0, (elapsed / duration) * 100)) : 0;
    els['now-playing-fill'].style.width = `${pct}%`;
    els['now-playing-time'].textContent = duration
      ? `${formatClock(elapsed)} / ${formatClock(duration)}`
      : formatClock(elapsed);

    bar.classList.toggle('is-playing', stateValue === 'playing');
    bar.classList.toggle('is-paused', stateValue === 'paused');
    bar.classList.toggle('is-stopped', stateValue === 'stopped');
    bar.hidden = false;
  }

  function selectedPlayer() {
    const { players } = state.ha;
    if (!players.length) return null;
    if (players.length === 1) return players[0].entity_id;
    const chosen = els['player-select'].value || localStorage.getItem(PLAYER_STORAGE_KEY);
    return players.some((player) => player.entity_id === chosen) ? chosen : players[0].entity_id;
  }

  /** Show the Play button / player picker when Home Assistant and a player are available. */
  function renderPlayControls(album) {
    const { available, players } = state.ha;
    const canPlay = available && players.length > 0 && Boolean(album.spotify_id);
    const playButton = els['detail-play'];
    const select = els['player-select'];
    const phoneLink = els['detail-play-phone'];

    // On a phone/tablet with the Music Assistant app installed, let the MA app play the
    // album on its built-in local player (deep link documented by the MA mobile app).
    if (IS_MOBILE && album.spotify_id) {
      const uri = encodeURIComponent(`spotify://album/${album.spotify_id}`);
      phoneLink.href = `musicassistant://app/play?uri=${uri}&player=local&option=replace`;
      phoneLink.hidden = false;
    } else {
      phoneLink.hidden = true;
      phoneLink.removeAttribute('href');
    }

    playButton.hidden = !canPlay;
    playButton.disabled = !canPlay || state.playPending;
    if (!canPlay) {
      select.hidden = true;
      select.innerHTML = '';
      return;
    }
    if (players.length > 1) {
      const saved = localStorage.getItem(PLAYER_STORAGE_KEY);
      const chosen = players.some((player) => player.entity_id === saved) ? saved : players[0].entity_id;
      select.innerHTML = '';
      for (const player of players) {
        const option = document.createElement('option');
        option.value = player.entity_id;
        option.textContent = player.name;
        option.selected = player.entity_id === chosen;
        select.appendChild(option);
      }
      select.hidden = false;
    } else {
      select.hidden = true;
      select.innerHTML = '';
    }
  }

  async function playCurrentAlbum() {
    const album = currentAlbum();
    if (!album || state.playPending) return;
    const player = selectedPlayer();
    if (!player) return;
    state.playPending = true;
    els['detail-play'].disabled = true;
    try {
      const result = await api(`api/albums/${album.id}/play`, {
        method: 'POST',
        body: JSON.stringify({ player }),
      });
      toast(`Playing “${album.album}” on ${result.player_name}`);
    } catch (error) {
      toast(error.message || 'Could not start playback');
    } finally {
      state.playPending = false;
      if (state.currentId === album.id) els['detail-play'].disabled = false;
    }
  }

  async function openDetail(id) {
    if (state.currentId != null && state.currentId !== id) await flushNotes();
    const album = state.albums.find((item) => item.id === id);
    if (!album) return;

    window.clearTimeout(state.notesTimer);
    state.notesDirty = false;
    state.currentId = id;
    els.notes.value = album.notes;
    setNotesStatus('');
    renderDetail(album);
    if (!els.detail.open) els.detail.showModal();
    document.body.classList.add('modal-open');

    // Players come and go in the background: refresh the list while the dialog is open.
    refreshHaStatusInBackground();
  }

  async function toggleHeard() {
    const album = currentAlbum();
    if (!album) return;
    await patchProgress(album.id, { heard: !album.heard });
  }

  // ---------------------------------------------------------------- events

  function bindEvents() {
    // Filters
    let searchTimer = null;
    els.search.addEventListener('input', () => {
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(() => {
        state.filters.search = els.search.value;
        applyFilters();
      }, 120);
    });
    els['heard-filter'].addEventListener('change', () => {
      state.filters.heard = els['heard-filter'].value;
      applyFilters();
    });
    els['rating-filter'].addEventListener('change', () => {
      state.filters.rating = els['rating-filter'].value;
      applyFilters();
    });
    els.sort.addEventListener('change', () => {
      state.filters.sort = els.sort.value;
      applyFilters();
    });
    els['decade-chips'].addEventListener('click', (event) => {
      const chip = event.target.closest('.chip');
      if (!chip) return;
      state.filters.decade = chip.dataset.decade;
      syncDecadeChips();
      applyFilters();
    });

    // Grid: open the detail dialog
    els.grid.addEventListener('click', (event) => {
      const card = event.target.closest('.card');
      if (card) openDetail(Number(card.dataset.id));
    });
    els.grid.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      const card = event.target.closest('.card');
      if (!card) return;
      event.preventDefault();
      openDetail(Number(card.dataset.id));
    });

    // Detail dialog
    els['detail-close'].addEventListener('click', () => els.detail.close());
    els.detail.addEventListener('click', (event) => {
      if (event.target === els.detail) els.detail.close(); // click on backdrop
    });
    els.detail.addEventListener('close', async () => {
      document.body.classList.remove('modal-open');
      const id = state.currentId;
      await flushNotes();
      if (state.currentId === id) state.currentId = null;
    });

    // Now playing bar: open the matched album
    els['now-playing-open'].addEventListener('click', () => {
      const albumId = els['now-playing-open'].dataset.albumId;
      if (albumId) openDetail(Number(albumId));
    });

    // Rating widget
    els.stars.addEventListener('pointermove', (event) => {
      const album = currentAlbum();
      if (album) setStarsVisual(ratingFromPointer(event));
    });
    els.stars.addEventListener('pointerleave', () => {
      const album = currentAlbum();
      if (album) setStarsVisual(album.rating);
    });
    els.stars.addEventListener('click', (event) => setRating(ratingFromPointer(event)));
    els.stars.addEventListener('keydown', (event) => {
      const album = currentAlbum();
      if (!album) return;
      const current = album.rating || 0;
      let next;
      switch (event.key) {
        case 'ArrowRight':
        case 'ArrowUp':
          next = Math.min(5, current + 0.5);
          break;
        case 'ArrowLeft':
        case 'ArrowDown':
          next = current - 0.5 >= 0.5 ? current - 0.5 : null;
          break;
        case 'Home':
          next = 0.5;
          break;
        case 'End':
          next = 5;
          break;
        case 'Delete':
        case 'Backspace':
          next = null;
          break;
        default:
          return;
      }
      event.preventDefault();
      setRating(next);
    });
    els['rating-clear'].addEventListener('click', () => setRating(null));

    // Heard toggle
    els['heard-toggle'].addEventListener('click', toggleHeard);

    // Music Assistant playback
    els['detail-play'].addEventListener('click', playCurrentAlbum);
    els['player-select'].addEventListener('change', () => {
      localStorage.setItem(PLAYER_STORAGE_KEY, els['player-select'].value);
    });

    // Notes (auto-save half a second after typing stops, and on blur)
    els.notes.addEventListener('input', () => {
      state.notesDirty = true;
      setNotesStatus('Saving…');
      window.clearTimeout(state.notesTimer);
      state.notesTimer = window.setTimeout(flushNotes, 500);
    });
    els.notes.addEventListener('blur', () => {
      if (state.notesDirty) flushNotes();
    });

    // Catch up on background changes (auto-heard) when the app regains focus
    window.addEventListener('focus', refreshOnFocus);
    document.addEventListener('visibilitychange', refreshOnFocus);
  }

  // ------------------------------------------------------------------ init

  async function init() {
    buildStars();
    bindEvents();
    try {
      const data = await api('api/albums');
      state.albums = data.albums;
    } catch (error) {
      els['empty-state'].textContent = `Could not load albums: ${error.message}`;
      els['empty-state'].hidden = false;
      return;
    }
    await loadHaStatus();
    els['total-count'].textContent = String(state.albums.length);
    renderDecadeChips();
    updateHeader();
    applyFilters();
    await loadNowPlaying();
    window.setInterval(() => {
      if (document.visibilityState !== 'hidden') loadNowPlaying();
    }, 3000);
  }

  init();
})();
