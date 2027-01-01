let allTracks = [];
let pollTimer = null;

async function loadStatus() {
  const res = await fetch('/api/status');
  const data = await res.json();
  const badge = document.getElementById('statusBadge');
  badge.textContent = data.navidrome_connected
    ? `Navidrome OK • ${data.synced_count}/${data.tracks_count} reliés • v5: ${data.v5_analyzed_count} • ${data.lyrics_count} LRC`
    : `Navidrome non relié • ${data.tracks_count} titres`;
  if (data.navidrome_connected) badge.classList.add('ok');
}

async function pollProgress() {
  const res = await fetch('/api/progress');
  const data = await res.json();

  const map = [
    ['organize', 'orgBar', 'orgPct', 'orgLog', 'organizeBtn'],
    ['analyze', 'anBar', 'anPct', 'analyzeLog', 'analyzeBtn'],
    ['playlists', 'plBar', 'plPct', 'plLog', 'autoPlBtn'],
    ['lyrics', 'lyrBar', 'lyrPct', 'lyrLog', 'lyricsBtn'],
  ];
  let anyRunning = false;
  for (const [k, bar, pct, log, btn] of map) {
    const t = data[k];
    document.getElementById(bar).style.width = `${t.percent}%`;
    document.getElementById(pct).textContent = `${t.percent}% (${t.current}/${t.total})`;
    document.getElementById(log).textContent = t.message;
    document.getElementById(btn).disabled = t.running;
    if (t.running) anyRunning = true;
  }

  if (anyRunning) {
    if (!pollTimer) pollTimer = setInterval(pollProgress, 700);
  } else if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
    loadStatus();
  }
}

async function loadLibrary() {
  const res = await fetch('/api/tracks');
  const data = await res.json();
  allTracks = data.tracks || [];
  renderLibrary(allTracks);
}

function renderLibrary(tracks) {
  const ul = document.getElementById('libraryList');
  ul.innerHTML = tracks.slice(0, 200).map(t => `
    <li class="track-item">
      <div>
        <strong>${t.title || 'Sans titre'}</strong>
        <div class="track-meta">${t.artist || 'Inconnu'} • ${t.album || ''} ${t.year ? '('+t.year+')' : ''}</div>
      </div>
      <div>
        ${t.mood ? `<span class="pill pill-mood">${t.mood}</span>` : ''}
        <span class="pill">${Math.round(t.bpm || 0)} BPM</span>
        ${t.camelot_key ? `<span class="pill">${t.camelot_key}</span>` : ''}
        ${t.has_lyrics ? '<span class="pill">LRC</span>' : ''}
        <button class="btn btn-sm" onclick="startRadio(${t.id})">📻 Radio</button>
      </div>
    </li>
  `).join('');
}

async function startRadio(trackId) {
  const log = document.getElementById('radioLog');
  log.textContent = 'Création de la Radio dans Navidrome...';
  const res = await fetch('/api/radio', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ track_id: trackId, limit: 25, push_to_navidrome: true })
  });
  const data = await res.json();
  log.textContent = data.pushed_to_navidrome
    ? `Playlist "${data.playlist_name}" (${data.pushed_count} titres) envoyée dans Symfonium !`
    : `Radio générée localement, mais 0 titre relié à Navidrome (lance Scanner & Recalculer).`;
}

async function loadAudit() {
  const res = await fetch('/api/audit');
  const data = await res.json();
  document.getElementById('dupList').innerHTML = data.duplicates.length
    ? data.duplicates.map(d => `
      <li class="track-item">
        <div>
          <strong>${d.artist} - ${d.title}</strong> (${d.count} copies)
          <div class="track-meta">${d.files.map(f => `${f.file_path} (${f.bitrate} kbps)`).join(' | ')}</div>
        </div>
        <button class="btn btn-sm btn-danger" onclick="delTrack(${d.files[d.files.length-1].id})">Supprimer la moins bonne</button>
      </li>`).join('')
    : '<li class="track-meta">Aucun doublon détecté.</li>';

  const issues = [...data.corrupted.map(t => ({...t, tag: 'Corrompu'})), ...data.low_quality.map(t => ({...t, tag: `${t.bitrate} kbps`}))];
  document.getElementById('qualList').innerHTML = issues.length
    ? issues.map(t => `
      <li class="track-item">
        <div><strong>${t.artist} - ${t.title}</strong><div class="track-meta">${t.file_path}</div></div>
        <span class="pill">${t.tag}</span>
      </li>`).join('')
    : '<li class="track-meta">Bibliothèque saine !</li>';
}

async function delTrack(id) {
  if (!confirm('Supprimer ce fichier en double du NAS ?')) return;
  await fetch(`/api/tracks/${id}`, { method: 'DELETE' });
  loadAudit();
}

async function loadWrapped(days = 30) {
  const res = await fetch(`/api/wrapped?days=${days}`);
  const d = await res.json();
  document.getElementById('wrappedStats').innerHTML = `
    <div class="stat-box"><div class="stat-val">${d.plays_count}</div><div class="track-meta">Écoutes (${d.days}j)</div></div>
    <div class="stat-box"><div class="stat-val">${d.skips_count}</div><div class="track-meta">Skips (${d.skip_rate}%)</div></div>
    <div class="stat-box"><div class="stat-val">${d.total_minutes} min</div><div class="track-meta">Temps d'écoute</div></div>
    <div class="stat-box"><div class="stat-val">${d.peak_hour !== null ? d.peak_hour + 'h' : '-'}</div><div class="track-meta">Heure de pointe</div></div>
  `;
  document.getElementById('wrappedTop').innerHTML = d.top_tracks.map(t => `
    <li class="track-item">
      <div><strong>${t.title}</strong> <span class="track-meta">${t.artist}</span></div>
      <div><span class="pill">Score ${t.affinity_score}</span><span class="pill">${t.play_count} écoutes</span></div>
    </li>
  `).join('');
  document.getElementById('wrappedSkipped').innerHTML = d.most_skipped.length
    ? d.most_skipped.map(t => `
      <li class="track-item">
        <div><strong>${t.title}</strong> <span class="track-meta">${t.artist}</span></div>
        <div><span class="pill">${t.skip_count} skips</span>${t.rating === 1 ? '<span class="pill">Banni 1★</span>' : ''}</div>
      </li>`).join('')
    : '<li class="track-meta">Aucun titre skippé pour le moment.</li>';
}

document.querySelectorAll('.tab').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab, .panel').forEach(el => el.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add('active');
    if (btn.dataset.tab === 'library') loadLibrary();
    if (btn.dataset.tab === 'organizer') pollProgress();
    if (btn.dataset.tab === 'audit') loadAudit();
    if (btn.dataset.tab === 'wrapped') loadWrapped(30);
  });
});

document.querySelectorAll('.chip').forEach(chip => {
  chip.addEventListener('click', () => {
    document.getElementById('promptInput').value = chip.dataset.prompt;
  });
});

document.getElementById('generateBtn').addEventListener('click', async () => {
  const prompt = document.getElementById('promptInput').value.trim();
  if (!prompt) return;
  const log = document.getElementById('djLog');
  log.textContent = 'Génération du mix harmonique en cours...';
  const res = await fetch('/api/ai-dj', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      prompt,
      limit: parseInt(document.getElementById('limitInput').value, 10) || 25,
      push_to_navidrome: document.getElementById('pushCheck').checked
    })
  });
  const data = await res.json();
  if (data.pushed_to_navidrome) {
    log.textContent = `Playlist "${data.playlist_name}" (${data.pushed_count} titres) créée dans Navidrome ! Ouvre Symfonium.`;
  } else if (document.getElementById('pushCheck').checked) {
    log.textContent = `Mix généré (${data.tracks.length} titres), mais non envoyé à Navidrome (0 titre relié : lance Scanner & Recalculer).`;
  } else {
    log.textContent = `Mix généré (${data.tracks.length} titres).`;
  }
  document.getElementById('mixTitle').textContent = data.playlist_name;
  document.getElementById('mixTracks').innerHTML = data.tracks.map(t => `
    <li class="track-item">
      <div><strong>${t.title}</strong><div class="track-meta">${t.artist}</div></div>
      <div>
        ${t.mood ? `<span class="pill pill-mood">${t.mood}</span>` : ''}
        <span class="pill">${Math.round(t.bpm || 0)} BPM</span>
        ${t.camelot_key ? `<span class="pill">${t.camelot_key}</span>` : ''}
      </div>
    </li>
  `).join('');
  document.getElementById('mixResult').style.display = 'block';
});

document.getElementById('organizeBtn').addEventListener('click', async () => {
  await fetch('/api/organize', { method: 'POST' });
  pollProgress();
});
document.getElementById('analyzeBtn').addEventListener('click', async () => {
  await fetch('/api/analyze', { method: 'POST' });
  pollProgress();
});
document.getElementById('autoPlBtn').addEventListener('click', async () => {
  await fetch('/api/auto-playlists', { method: 'POST' });
  pollProgress();
});
document.getElementById('lyricsBtn').addEventListener('click', async () => {
  await fetch('/api/lyrics?force=true', { method: 'POST' });
  pollProgress();
});

document.getElementById('searchInput').addEventListener('input', (e) => {
  const q = e.target.value.toLowerCase();
  renderLibrary(allTracks.filter(t =>
    `${t.title} ${t.artist} ${t.album} ${t.genre} ${t.mood}`.toLowerCase().includes(q)
  ));
});

loadStatus();
pollProgress();
