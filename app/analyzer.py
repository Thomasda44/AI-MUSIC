import asyncio
import os
from pathlib import Path
from typing import Dict, List, Any
import librosa
import numpy as np
from app.config import MUSIC_DIR
from app.database import (
    get_track_by_path, upsert_track, sync_navidrome_metadata, prune_missing_tracks
)
from app.organizer import AUDIO_EXTS, read_basic_tags, has_embedded_cover
from app.navidrome import NavidromeClient
from app.progress import start_task, update_task, finish_task

CAMELOT_MAJOR = ["8B", "3B", "10B", "5B", "12B", "7B", "2B", "9B", "4B", "11B", "6B", "1B"]
CAMELOT_MINOR = ["5A", "12A", "7A", "2A", "9A", "4A", "11A", "6A", "1A", "8A", "3A", "10A"]


def detect_camelot_key(y: np.ndarray, sr: int) -> str:
    try:
        chroma = librosa.feature.chroma_cqt(y=y, sr=sr)
        chroma_mean = np.mean(chroma, axis=1)
        major_profile = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
        minor_profile = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
        best_score = -1.0
        best_key = "8A"
        for i in range(12):
            maj_corr = float(np.corrcoef(chroma_mean, np.roll(major_profile, i))[0, 1])
            min_corr = float(np.corrcoef(chroma_mean, np.roll(minor_profile, i))[0, 1])
            if maj_corr > best_score:
                best_score = maj_corr
                best_key = CAMELOT_MAJOR[i]
            if min_corr > best_score:
                best_score = min_corr
                best_key = CAMELOT_MINOR[i]
        return best_key
    except Exception:
        return ""


def analyze_audio_features(file_path: str) -> Dict[str, Any]:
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
        camelot = detect_camelot_key(y, sr)
        return {
            "bpm": round(bpm, 1),
            "energy": energy,
            "brightness": brightness,
            "camelot_key": camelot,
            "corrupted": 0,
        }
    except Exception:
        return {"bpm": 0.0, "energy": 0.5, "brightness": 0.5, "camelot_key": "", "corrupted": 1}


async def analyze_single_file(full_path: str):
    rel_path = os.path.relpath(full_path, MUSIC_DIR).replace("\\", "/")
    existing = get_track_by_path(rel_path)
    has_lrc = int(Path(full_path).with_suffix(".lrc").exists())
    has_cov = int(await asyncio.to_thread(has_embedded_cover, full_path))
    meta = await asyncio.to_thread(read_basic_tags, full_path)
    feats = await asyncio.to_thread(analyze_audio_features, full_path)
    added_at = int(os.path.getmtime(full_path)) if os.path.exists(full_path) else 0

    upsert_track({
        "file_path": rel_path,
        "navidrome_id": existing["navidrome_id"] if existing else None,
        "title": meta["title"],
        "artist": meta["artist"],
        "album": meta["album"],
        "genre": meta["genre"],
        "year": meta["year"],
        "duration": meta["duration"],
        "bitrate": meta["bitrate"],
        "bpm": feats["bpm"],
        "energy": feats["energy"],
        "brightness": feats["brightness"],
        "camelot_key": feats["camelot_key"],
        "corrupted": feats["corrupted"],
        "has_lyrics": has_lrc,
        "has_cover": has_cov,
        "analyzed": 1,
        "added_at": added_at,
    })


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
            has_cov = int(await asyncio.to_thread(has_embedded_cover, full_path))
            meta = await asyncio.to_thread(read_basic_tags, full_path)
            added_at = int(os.path.getmtime(full_path)) if os.path.exists(full_path) else 0

            if existing and existing["analyzed"] == 1 and existing.get("camelot_key") and not force:
                feats = {
                    "bpm": existing["bpm"],
                    "energy": existing["energy"],
                    "brightness": existing["brightness"],
                    "camelot_key": existing["camelot_key"],
                    "corrupted": existing.get("corrupted", 0),
                }
                update_task("analyze", idx, total, f"Déjà analysé ({idx}/{total}) : {meta['title']}")
            else:
                update_task("analyze", idx - 1, total, f"BPM/Énergie/Camelot ({idx}/{total}) : {meta['title']}")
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
                "bitrate": meta["bitrate"],
                "bpm": feats["bpm"],
                "energy": feats["energy"],
                "brightness": feats["brightness"],
                "camelot_key": feats["camelot_key"],
                "corrupted": feats["corrupted"],
                "has_lyrics": has_lrc,
                "has_cover": has_cov,
                "analyzed": 1,
                "added_at": added_at,
            })
            update_task("analyze", idx, total, f"OK ({idx}/{total}) : {meta['title']} ({round(feats['bpm'])} BPM • {feats['camelot_key']})")

        prune_missing_tracks(valid_paths)

        synced_ids = 0
        nd = NavidromeClient()
        if nd.is_configured():
            update_task("analyze", total, total, "Synchro Navidrome (IDs, écoutes, favoris, étoiles)...")
            try:
                songs = await nd.fetch_all_songs()
                for s in songs:
                    nd_path = s.get("path", "").replace("\\", "/")
                    matched = sync_navidrome_metadata(
                        nd_path,
                        s["id"],
                        int(s.get("playCount", 0) or 0),
                        1 if s.get("starred") else 0,
                        int(s.get("userRating", 0) or 0),
                        title=s.get("title", ""),
                        artist=s.get("artist", ""),
                    )
                    if matched:
                        synced_ids += 1
            except Exception:
                pass

        finish_task(
            "analyze",
            f"Terminé ! {total} titres scannés, {newly_analyzed} analysés (BPM/Camelot), {synced_ids} réellement reliés à Navidrome.",
        )
    except Exception as e:
        finish_task("analyze", f"Erreur pendant l'analyse : {e}", error=str(e))
