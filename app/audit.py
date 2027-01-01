import re
import time
from collections import defaultdict
from typing import Dict, Any, List
from app.database import get_all_tracks, get_listening_events


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def get_library_audit() -> Dict[str, Any]:
    tracks = get_all_tracks()
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    low_quality = []
    corrupted = []

    for t in tracks:
        if t.get("corrupted"):
            corrupted.append(t)
        elif 0 < (t.get("bitrate", 0) or 0) < 128:
            low_quality.append(t)

        key = f"{_norm(t.get('artist',''))}::{_norm(t.get('title',''))}"
        if len(key) > 4:
            groups[key].append(t)

    duplicates = []
    for key, items in groups.items():
        if len(items) > 1:
            items_sorted = sorted(items, key=lambda x: (x.get("bitrate", 0) or 0), reverse=True)
            duplicates.append({
                "artist": items_sorted[0].get("artist"),
                "title": items_sorted[0].get("title"),
                "count": len(items_sorted),
                "files": [
                    {"id": x["id"], "file_path": x["file_path"], "bitrate": x.get("bitrate", 0)}
                    for x in items_sorted
                ],
            })

    return {
        "duplicates": duplicates[:100],
        "low_quality": low_quality[:100],
        "corrupted": corrupted[:100],
    }


def get_wrapped_stats(days: int = 30) -> Dict[str, Any]:
    since = int(time.time()) - days * 86400
    events = get_listening_events(since)
    tracks = get_all_tracks()

    plays = [e for e in events if e["event_type"] == "play"]
    skips = [e for e in events if e["event_type"] == "skip"]
    total_minutes = round(sum(e.get("duration_listened", 0) for e in plays) / 60.0, 1)

    artist_counts = defaultdict(int)
    hour_counts = defaultdict(int)
    for e in plays:
        artist_counts[e.get("artist") or "Inconnu"] += 1
        hour_counts[e.get("hour_of_day", 0)] += 1

    # Complète avec play_count global Navidrome si peu d'événements récents
    top_tracks = sorted(tracks, key=lambda t: (t.get("affinity_score", 0), t.get("play_count", 0)), reverse=True)[:10]
    most_skipped = sorted(
        [t for t in tracks if t.get("skip_count", 0) > 0 or t.get("rating", 0) == 1],
        key=lambda t: (t.get("skip_count", 0), 1 if t.get("rating") == 1 else 0),
        reverse=True,
    )[:10]

    peak_hour = max(hour_counts.items(), key=lambda x: x[1])[0] if hour_counts else None
    skip_rate = round((len(skips) / max(1, len(plays) + len(skips))) * 100, 1)

    return {
        "days": days,
        "plays_count": len(plays),
        "skips_count": len(skips),
        "skip_rate": skip_rate,
        "total_minutes": total_minutes,
        "peak_hour": peak_hour,
        "top_artists": sorted(artist_counts.items(), key=lambda x: x[1], reverse=True)[:8],
        "top_tracks": top_tracks,
        "most_skipped": most_skipped,
    }
