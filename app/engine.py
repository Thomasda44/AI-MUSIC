import asyncio
import time
from collections import defaultdict
from typing import Dict, Any
from app.config import AUTO_PLAYLIST_HOURS, AUTO_LYRICS_HOURS
from app.database import (
    get_all_tracks, get_listening_events, record_listening_event, update_affinity_scores
)
from app.navidrome import NavidromeClient
from app.ai_dj import harmonic_and_energy_sort
from app.organizer import download_missing_lyrics
from app.progress import TASKS, start_task, update_task, finish_task

_NOW_PLAYING_STATE: Dict[str, Dict[str, Any]] = {}


def recalculate_all_affinities():
    tracks = get_all_tracks()
    if not tracks:
        return

    now = int(time.time())
    seven_days = 7 * 86400

    artist_bonus: Dict[str, float] = defaultdict(float)
    genre_bonus: Dict[str, float] = defaultdict(float)

    for t in tracks:
        a = (t.get("artist") or "").lower()
        g = (t.get("genre") or "").lower()
        delta = (t.get("play_count", 0) * 0.25) + (2.0 if t.get("starred") else 0.0) - (t.get("skip_count", 0) * 0.6)
        if a:
            artist_bonus[a] += delta
        if g:
            genre_bonus[g] += delta * 0.3

    scores: Dict[int, float] = {}
    for t in tracks:
        if t.get("rating", 0) == 1:
            scores[t["id"]] = -100.0
            continue

        base = 0.0
        base += min(10.0, t.get("play_count", 0) * 0.8)
        base += 5.0 if t.get("starred") else 0.0
        if t.get("rating", 0) >= 4:
            base += 3.0
        base -= t.get("skip_count", 0) * 2.5

        last_played = t.get("last_played_at", 0) or 0
        if last_played > 0 and (now - last_played) < seven_days:
            recency_ratio = 1.0 - ((now - last_played) / seven_days)
            base -= recency_ratio * 3.0

        a = (t.get("artist") or "").lower()
        g = (t.get("genre") or "").lower()
        base += max(-3.0, min(4.0, artist_bonus.get(a, 0.0) * 0.25))
        base += max(-2.0, min(2.0, genre_bonus.get(g, 0.0) * 0.15))

        scores[t["id"]] = round(base, 2)

    update_affinity_scores(scores)


async def poll_now_playing_loop():
    nd = NavidromeClient()
    while True:
        try:
            if nd.is_configured():
                entries = await nd.get_now_playing()
                now = time.time()
                current_ids = {}
                for e in entries:
                    sid = e.get("id")
                    if sid:
                        current_ids[sid] = {
                            "duration": float(e.get("duration", 180) or 180),
                            "first_seen": _NOW_PLAYING_STATE.get(sid, {}).get("first_seen", now),
                            "last_seen": now,
                        }

                for old_id, info in list(_NOW_PLAYING_STATE.items()):
                    if old_id not in current_ids:
                        elapsed = now - info["first_seen"]
                        dur = info["duration"]
                        if 5 <= elapsed < max(35.0, dur * 0.45):
                            record_listening_event(old_id, "skip", elapsed)
                            recalculate_all_affinities()
                        elif elapsed >= max(45.0, dur * 0.65):
                            record_listening_event(old_id, "play", elapsed)
                            recalculate_all_affinities()
                        del _NOW_PLAYING_STATE[old_id]

                for sid, info in current_ids.items():
                    _NOW_PLAYING_STATE[sid] = info
        except Exception:
            pass
        await asyncio.sleep(15)


async def generate_auto_playlists():
    nd = NavidromeClient()
    if not nd.is_configured():
        finish_task("playlists", "Navidrome non configuré.", error="not_configured")
        return

    start_task("playlists", 6, "Recalcul des scores d'affinité...")
    recalculate_all_affinities()
    tracks = [
        t for t in get_all_tracks()
        if t.get("navidrome_id") and t.get("rating", 0) != 1 and not t.get("corrupted")
    ]
    if not tracks:
        finish_task("playlists", "Aucun titre relié à Navidrome. Lance d'abord Scanner & Analyser.")
        return

    now = int(time.time())
    hour = time.localtime(now).tm_hour
    thirty_days = 30 * 86400

    events = get_listening_events(now - 90 * 86400)
    hour_artists = defaultdict(int)
    for ev in events:
        if ev["event_type"] == "play" and abs(ev["hour_of_day"] - hour) <= 3:
            hour_artists[(ev["artist"] or "").lower()] += 1

    created = []
    try:
        # 1. Daily Mix (25 titres)
        update_task("playlists", 1, 6, "Création de 🔥 Daily Mix...")
        daily_scored = sorted(
            tracks,
            key=lambda t: t.get("affinity_score", 0) + hour_artists.get((t.get("artist") or "").lower(), 0) * 1.5,
            reverse=True,
        )[:25]
        daily_sorted = harmonic_and_energy_sort(daily_scored, "curve")
        await nd.create_or_replace_playlist("🔥 AI Daily Mix", [t["navidrome_id"] for t in daily_sorted])
        created.append(f"Daily Mix ({len(daily_sorted)})")

        # 2. Conduite / Énergie (complète jusqu'à 25 si seuils stricts trop étroits)
        update_task("playlists", 2, 6, "Création de 🚗 Conduite & Énergie...")
        drive = [t for t in tracks if (t.get("bpm", 0) >= 115 and t.get("energy", 0) >= 0.5)]
        if len(drive) < 20:
            drive = sorted(tracks, key=lambda t: (t.get("energy", 0) * 2 + (t.get("bpm", 0) / 180.0)), reverse=True)[:25]
        else:
            drive = sorted(drive, key=lambda t: t.get("affinity_score", 0), reverse=True)[:25]
        if drive:
            drive = harmonic_and_energy_sort(drive, "curve")
            await nd.create_or_replace_playlist("🚗 AI Conduite & Énergie", [t["navidrome_id"] for t in drive])
            created.append(f"Conduite ({len(drive)})")

        # 3. Chill / Fond sonore (complète jusqu'à 25 si seuils stricts trop étroits)
        update_task("playlists", 3, 6, "Création de 🌙 Chill & Fond sonore...")
        chill = [t for t in tracks if (0 < t.get("bpm", 0) <= 108 and t.get("energy", 0) <= 0.55)]
        if len(chill) < 20:
            chill = sorted(tracks, key=lambda t: (t.get("energy", 0.5) * 2 + (t.get("bpm", 120) / 180.0)))[:25]
        else:
            chill = sorted(chill, key=lambda t: t.get("affinity_score", 0), reverse=True)[:25]
        if chill:
            chill = harmonic_and_energy_sort(chill, "energy_asc")
            await nd.create_or_replace_playlist("🌙 AI Chill & Fond sonore", [t["navidrome_id"] for t in chill])
            created.append(f"Chill ({len(chill)})")

        # 4. Nouveautés & Ajouts récents
        update_task("playlists", 4, 6, "Création de ✨ Nouveautés & Ajouts récents...")
        recent = sorted(
            tracks,
            key=lambda t: (int(str(t.get("year") or "0")[:4]) if str(t.get("year") or "")[:4].isdigit() else 0, t.get("added_at", 0)),
            reverse=True,
        )[:25]
        if recent:
            await nd.create_or_replace_playlist("✨ AI Nouveautés & Récents", [t["navidrome_id"] for t in recent])
            created.append(f"Nouveautés ({len(recent)})")

        # 5. Pépites oubliées / Découvertes
        update_task("playlists", 5, 6, "Création de 🧭 Pépites oubliées...")
        forgotten = [
            t for t in tracks
            if (t.get("play_count", 0) >= 1 or t.get("starred"))
            and (t.get("last_played_at", 0) == 0 or (now - t.get("last_played_at", 0)) > thirty_days)
        ]
        if len(forgotten) < 15:
            forgotten = [t for t in tracks if t.get("play_count", 0) == 0 and t.get("skip_count", 0) == 0]
        forgotten = sorted(forgotten, key=lambda t: t.get("affinity_score", 0), reverse=True)[:25]
        if forgotten:
            await nd.create_or_replace_playlist("🧭 AI Pépites & Découvertes", [t["navidrome_id"] for t in forgotten])
            created.append(f"Pépites ({len(forgotten)})")

        # 6. Capsules Décennies
        update_task("playlists", 6, 6, "Création des Capsules Décennies...")
        by_decade = defaultdict(list)
        for t in tracks:
            y_str = str(t.get("year") or "")[:4]
            if y_str.isdigit():
                dec = (int(y_str) // 10) * 10
                if 1970 <= dec <= 2020:
                    by_decade[dec].append(t)
        for dec, dec_tracks in sorted(by_decade.items(), key=lambda x: len(x[1]), reverse=True)[:2]:
            if len(dec_tracks) >= 8:
                top_dec = sorted(dec_tracks, key=lambda t: t.get("affinity_score", 0), reverse=True)[:25]
                name = f"🕰️ AI Années {dec}"
                await nd.create_or_replace_playlist(name, [t["navidrome_id"] for t in top_dec])
                created.append(f"Années {dec} ({len(top_dec)})")

        finish_task("playlists", f"Terminé ({len(tracks)} titres reliés) ! Créées : {', '.join(created)}.")
    except Exception as e:
        finish_task("playlists", f"Erreur auto-playlists : {e}", error=str(e))


async def periodic_playlists_loop():
    while True:
        await asyncio.sleep(max(1, AUTO_PLAYLIST_HOURS) * 3600)
        try:
            await generate_auto_playlists()
        except Exception:
            pass


async def periodic_lyrics_loop():
    """Télécharge automatiquement les paroles .lrc manquantes 2 min après démarrage puis toutes les 24h."""
    await asyncio.sleep(120)
    while True:
        try:
            if not TASKS["lyrics"]["running"] and not TASKS["organize"]["running"]:
                await download_missing_lyrics(force=False)
        except Exception:
            pass
        await asyncio.sleep(max(1, AUTO_LYRICS_HOURS) * 3600)
