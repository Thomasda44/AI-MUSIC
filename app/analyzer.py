import asyncio
import os
from pathlib import Path
from typing import Dict, List, Any
import librosa
import numpy as np
from app.config import MUSIC_DIR, CURRENT_ANALYSIS_VERSION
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


def classify_mood(bpm: float, energy: float, danceability: float, brightness: float, camelot: str) -> str:
    is_minor = camelot.endswith("A")
    if danceability >= 0.56 and energy >= 0.52 and 112 <= bpm <= 148:
        return "Club / Dance"
    if energy >= 0.52 and danceability >= 0.34 and bpm >= 100:
        return "Énergique / Route"
    if energy < 0.45 and (is_minor or brightness < 0.42 or danceability < 0.30):
        return "Mélancolique / Calme"
    if energy < 0.52 and danceability < 0.55:
        return "Chill / Détente"
    return "Groove / Pop"


def analyze_audio_features(file_path: str) -> Dict[str, Any]:
    """Analyse v5 : séparation harmonique/percussive (HPSS), anti-double-tempo BPM, dansabilité et humeur."""
    try:
        y, sr = librosa.load(file_path, sr=22050, mono=True, offset=25.0, duration=45.0)
        if len(y) < sr * 8:
            y, sr = librosa.load(file_path, sr=22050, mono=True, duration=45.0)

        # Séparation Harmonique / Percussive pour distinguer une vraie batterie d'une ballade chantée fort
        y_harm, y_perc = librosa.effects.hpss(y)
        rms_total = float(np.mean(librosa.feature.rms(y=y)))
        rms_perc = float(np.mean(librosa.feature.rms(y=y_perc)))
        rms_harm = float(np.mean(librosa.feature.rms(y=y_harm)))

        perc_ratio = rms_perc / (rms_harm + rms_perc + 1e-6)
        onset_env = librosa.onset.onset_strength(y=y_perc, sr=sr)
        onset_mean = float(np.mean(onset_env))
        onset_std = float(np.std(onset_env))

        # Tempo sur la piste percussive (beaucoup plus fiable que sur la voix)
        tempo, _ = librosa.beat.beat_track(onset_envelope=onset_env, sr=sr, start_bpm=115.0)
        bpm = float(np.atleast_1d(tempo)[0])

        # Anti-double-tempo : si BPM > 124 mais faible ratio percussif/impacts -> c'est une ballade doublée
        if bpm > 124.0 and (perc_ratio < 0.24 or onset_mean < 0.85):
            bpm = bpm / 2.0
        elif bpm > 168.0:
            bpm = bpm / 2.0

        # Dansabilité (0-1) : dépend du punch percussif + régularité des impacts
        danceability = min(1.0, max(0.0, (perc_ratio * 1.65) + min(0.45, onset_mean / 4.2)))
        # Énergie dynamique réelle (0-1) : volume + punch percussif + dynamique
        loudness_norm = min(1.0, rms_total / 0.24)
        punch_norm = min(1.0, onset_std / 2.5)
        energy = min(1.0, max(0.0, loudness_norm * 0.40 + danceability * 0.35 + punch_norm * 0.25))

        centroid = float(np.mean(librosa.feature.spectral_centroid(y=y, sr=sr)))
        brightness = min(1.0, round(centroid / 4500.0, 3))
        camelot = detect_camelot_key(y_harm, sr)

        bpm = round(bpm, 1)
        energy = round(energy, 3)
        danceability = round(danceability, 3)
        mood = classify_mood(bpm, energy, danceability, brightness, camelot)

        return {
            "bpm": bpm,
            "energy": energy,
            "danceability": danceability,
            "brightness": brightness,
            "camelot_key": camelot,
            "mood": mood,
            "corrupted": 0,
        }
    except Exception:
        return {
            "bpm": 0.0, "energy": 0.5, "danceability": 0.3,
            "brightness": 0.5, "camelot_key": "", "mood": "Inconnu", "corrupted": 1,
        }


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
        "danceability": feats["danceability"],
        "brightness": feats["brightness"],
        "camelot_key": feats["camelot_key"],
        "mood": feats["mood"],
        "analysis_version": CURRENT_ANALYSIS_VERSION,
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
    start_task("analyze", total, f"Analyse v5 (BPM/Dansabilité/Humeurs) de {total} fichier(s)...")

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

            # Recalcule automatiquement si ancienne version (< v5) ou si force=True
            is_up_to_date = (
                existing
                and existing.get("analysis_version", 0) >= CURRENT_ANALYSIS_VERSION
                and existing.get("mood")
                and not force
            )

            if is_up_to_date:
                feats = {
                    "bpm": existing["bpm"],
                    "energy": existing["energy"],
                    "danceability": existing.get("danceability", 0.5),
                    "brightness": existing["brightness"],
                    "camelot_key": existing["camelot_key"],
                    "mood": existing["mood"],
                    "corrupted": existing.get("corrupted", 0),
                }
                update_task("analyze", idx, total, f"Déjà en v5 ({idx}/{total}) : {meta['title']}")
            else:
                update_task("analyze", idx - 1, total, f"Recalcul v5 ({idx}/{total}) : {meta['artist']} - {meta['title']}")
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
                "danceability": feats["danceability"],
                "brightness": feats["brightness"],
                "camelot_key": feats["camelot_key"],
                "mood": feats["mood"],
                "analysis_version": CURRENT_ANALYSIS_VERSION,
                "corrupted": feats["corrupted"],
                "has_lyrics": has_lrc,
                "has_cover": has_cov,
                "analyzed": 1,
                "added_at": added_at,
            })
            update_task(
                "analyze", idx, total,
                f"OK ({idx}/{total}) : {meta['title']} • {round(feats['bpm'])} BPM • {feats['mood']}"
            )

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
            f"Terminé ! {total} titres scannés, {newly_analyzed} recalculés en v5 (BPM/Dansabilité/Humeurs), {synced_ids} reliés à Navidrome.",
        )
    except Exception as e:
        finish_task("analyze", f"Erreur pendant l'analyse : {e}", error=str(e))
