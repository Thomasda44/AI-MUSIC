import os
from pathlib import Path
from typing import Dict, Any
import librosa
import numpy as np
from app.config import MUSIC_DIR
from app.database import get_track_by_path, upsert_track, update_navidrome_id
from app.organizer import AUDIO_EXTS, read_basic_tags
from app.navidrome import NavidromeClient


def analyze_audio_features(file_path: str) -> Dict[str, float]:
    """Extrait BPM, énergie (0-1) et brillance spectrale (0-1) sur les 45s centrales."""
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


async def scan_and_analyze_library(force: bool = False) -> Dict[str, int]:
    os.makedirs(MUSIC_DIR, exist_ok=True)
    scanned = 0
    newly_analyzed = 0

    for root, _, files in os.walk(MUSIC_DIR):
        for fname in files:
            ext = Path(fname).suffix.lower()
            if ext not in AUDIO_EXTS:
                continue
            full_path = os.path.join(root, fname)
            rel_path = os.path.relpath(full_path, MUSIC_DIR).replace("\\", "/")
            existing = get_track_by_path(rel_path)

            has_lrc = int(Path(full_path).with_suffix(".lrc").exists())
            meta = read_basic_tags(full_path)

            if existing and existing["analyzed"] == 1 and not force:
                feats = {
                    "bpm": existing["bpm"],
                    "energy": existing["energy"],
                    "brightness": existing["brightness"],
                }
            else:
                feats = analyze_audio_features(full_path)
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
            scanned += 1

    # Synchronisation des IDs Navidrome pour pouvoir créer des playlists
    synced_ids = 0
    nd = NavidromeClient()
    if nd.is_configured():
        try:
            songs = await nd.fetch_all_songs()
            for s in songs:
                nd_path = s.get("path", "").replace("\\", "/")
                if nd_path:
                    update_navidrome_id(nd_path, s["id"])
                    synced_ids += 1
        except Exception:
            pass

    return {
        "total_scanned": scanned,
        "newly_analyzed": newly_analyzed,
        "navidrome_synced": synced_ids,
    }
