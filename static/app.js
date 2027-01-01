let allTracks = [];
let pollTimer = null;

async function loadStatus() {
  const res = await fetch('/api/status');
  const data = await res.json();
  const badge = document.getElementById('statusBadge');
  badge.textContent = data.navidrome_connected
    ? `Navidrome OK • ${data.tracks_count} titres`
    : `Navidrome non relié • ${data.tracks_count} titres`;
  if (data.navidrome_connected) badge.classList.add('ok');
}

async function pollProgress() {
  const res = await fetch('/api/progress');
  const data = await res.json();

  const org = data.organize;
  document.getElementById('orgBar').style.width = `${org.percent}%`;
  document.getElementById('orgPct').textContent = `${org.percent}% (${org.current}/${org.total})`;
  document.getElementById('orgLog').textContent = org.message;
  document.getElementById('organizeBtn').disabled = org.running;

  const an = data.analyze;
  document.getElementById('anBar').style.width = `${an.percent}%`;
  document.getElementById('anPct').textContent = `${an.percent}% (${an.current}/${an.total})`;
  document.getElementById('analyzeLog').textContent = an.message;
  document.getElementById('analyzeBtn').disabled = an.running;

  if (org.running || an.running) {
    if (!pollTimer) pollTimer = setInterval(pollProgress, 600);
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
        <div class="track-meta">${t.artist || 'Inconnu'} • ${t.album || ''}</div>
      </div>
      <div>
        <span class="pill">${Math.round(t.bpm || 0)} BPM</span>
        <span class="pill">Énergie ${Math.round((t.energy || 0) * 100)}%</span>
        ${t.has_lyrics ? '<span class="pill">LRC</span>' : ''}
      </div>
    </li>
  `).join('');
}

document.querySelectorAll('.tab').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab, .panel').forEach(el => el.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add('active');
    if (btn.dataset.tab === 'library') loadLibrary();
    if (btn.dataset.tab === 'organizer') pollProgress();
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
  log.textContent = 'Génération du mix en cours...';
  const res = await fetch('/api/ai-dj', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      prompt,
      limit: parseInt(document.getElementById('limitInput').value, 10) || 20,
      push_to_navidrome: document.getElementById('pushCheck').checked
    })
  });
  const data = await res.json();
  log.textContent = data.pushed_to_navidrome
    ? `Playlist "${data.playlist_name}" créée dans Navidrome ! Ouvre Symfonium pour l'écouter.`
    : `Mix généré (${data.tracks.length} titres).`;
  document.getElementById('mixTitle').textContent = data.playlist_name;
  document.getElementById('mixTracks').innerHTML = data.tracks.map(t => `
    <li class="track-item">
      <div>
        <strong>${t.title}</strong>
        <div class="track-meta">${t.artist}</div>
      </div>
      <div>
        <span class="pill">${Math.round(t.bpm || 0)} BPM</span>
        <span class="pill">${Math.round((t.energy || 0) * 100)}%</span>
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

document.getElementById('searchInput').addEventListener('input', (e) => {
  const q = e.target.value.toLowerCase();
  renderLibrary(allTracks.filter(t =>
    `${t.title} ${t.artist} ${t.album} ${t.genre}`.toLowerCase().includes(q)
  ));
});

loadStatus();
pollProgress();
