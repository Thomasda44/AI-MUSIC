import asyncio
import os
from pathlib import Path
from typing import Dict, List
import librosa
import numpy as np
from app.config import MUSIC_DIR
from app.database import get_track_by_path, upsert_track, update_navidrome_id, prune_missing_tracks
from app.organizer import AUDIO_EXTS, read_basic_tags
from app.navidrome import NavidromeClient
from app.progress import start_task, update_task, finish_task


def analyze_audio_features(file_path: str) -> Dict[str, float]:
    try:
        y, sr = librosa.load(file_path, sr=22050, mono=True, offset=20.0, duration=45.0)
        if len(y) < sr * 5:
            y, sr = librosa.load(file_path, sr=22050, mono=True, duration=45.0)
        tempo, _ = librosa.beat.beat_track(y=y, sr=sr)
        bpm = float(np.atleast_1d(tempo)[0])
        rms = float(np.mean(librosa.feature.rms(y=y)))
        energy = min(1.0, round(rms / 0.25, 3))
        centroid = float(np.mean(librosa.feature.spectral_centroid(y=y, sr=sr)))
        brightness = min(1.0, round(centroid / 4500.0, 3))
        return {
            "bpm": round(bpm, 1),
            "energy": energy,
            "brightness": brightness,
        }
    except Exception:
        return {"bpm": 0.0, "energy": 0.5, "brightness": 0.5}


async def scan_and_analyze_library(force: bool = False):
    os.makedirs(MUSIC_DIR, exist_ok=True)
    audio_files: List[str] = []
    for root, dirs, files in os.walk(MUSIC_DIR):
        dirs[:] = [d for d in dirs if d != ".zfs"]
        for fname in files:
            if Path(fname).suffix.lower() in AUDIO_EXTS:
                audio_files.append(os.path.join(root, fname))

    total = len(audio_files)
    start_task("analyze", total, f"Analyse de {total} fichier(s)...")

    if total == 0:
        finish_task("analyze", "Aucun fichier audio trouvé dans /music.")
        return

    newly_analyzed = 0
    valid_paths = set()

    try:
        for idx, full_path in enumerate(audio_files, start=1):
            rel_path = os.path.relpath(full_path, MUSIC_DIR).replace("\\", "/")
            valid_paths.add(rel_path)
            existing = get_track_by_path(rel_path)
            has_lrc = int(Path(full_path).with_suffix(".lrc").exists())
            meta = await asyncio.to_thread(read_basic_tags, full_path)

            if existing and existing["analyzed"] == 1 and not force:
                feats = {
                    "bpm": existing["bpm"],
                    "energy": existing["energy"],
                    "brightness": existing["brightness"],
                }
                update_task("analyze", idx, total, f"Déjà analysé ({idx}/{total}) : {meta['title']}")
            else:
                update_task("analyze", idx - 1, total, f"Calcul BPM/Énergie ({idx}/{total}) : {meta['title']}")
                feats = await asyncio.to_thread(analyze_audio_features, full_path)
                newly_analyzed += 1

            upsert_track({
                "file_path": rel_path,
                "navidrome_id": existing["navidrome_id"] if existing else None,
                "title": meta["title"],
                "artist": meta["artist"],
                "album": meta["album"],
                "genre": meta["genre"],
                "year": meta["year"],
                "duration": meta["duration"],
                "bpm": feats["bpm"],
                "energy": feats["energy"],
                "brightness": feats["brightness"],
                "has_lyrics": has_lrc,
                "analyzed": 1,
            })
            update_task("analyze", idx, total, f"Analysé ({idx}/{total}) : {meta['title']} ({round(feats['bpm'])} BPM)")

        prune_missing_tracks(valid_paths)

        synced_ids = 0
        nd = NavidromeClient()
        if nd.is_configured():
            update_task("analyze", total, total, "Synchronisation des IDs avec Navidrome...")
            try:
                songs = await nd.fetch_all_songs()
                for s in songs:
                    nd_path = s.get("path", "").replace("\\", "/")
                    if nd_path:
                        update_navidrome_id(nd_path, s["id"])
                        synced_ids += 1
            except Exception:
                pass

        finish_task(
            "analyze",
            f"Terminé ! {total} titres scannés, {newly_analyzed} nouvellement analysés, {synced_ids} reliés à Navidrome.",
        )
    except Exception as e:
        finish_task("analyze", f"Erreur pendant l'analyse : {e}", error=str(e))
