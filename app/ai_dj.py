import json
import re
from typing import Dict, Any, List
import httpx
from app.config import LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
from app.database import get_all_tracks, get_track_by_id


def camelot_distance(k1: str, k2: str) -> int:
    if not k1 or not k2 or len(k1) < 2 or len(k2) < 2:
        return 3
    try:
        n1, m1 = int(k1[:-1]), k1[-1]
        n2, m2 = int(k2[:-1]), k2[-1]
        diff = min(abs(n1 - n2), 12 - abs(n1 - n2))
        if m1 == m2:
            return diff
        return 0 if diff == 0 else diff + 1
    except Exception:
        return 3


def harmonic_and_energy_sort(tracks: List[Dict[str, Any]], mode: str = "curve") -> List[Dict[str, Any]]:
    if len(tracks) <= 2:
        return tracks

    if mode == "bpm_desc":
        return sorted(tracks, key=lambda t: t.get("bpm", 0), reverse=True)
    if mode == "energy_asc":
        return sorted(tracks, key=lambda t: t.get("energy", 0))

    by_energy = sorted(tracks, key=lambda t: (t.get("energy", 0.5), t.get("bpm", 100)))
    n = len(by_energy)
    warmup = by_energy[: max(1, n // 4)]
    cooldown = by_energy[max(1, n // 4) : max(2, n // 2)]
    peak = by_energy[max(2, n // 2) :]
    ordered = warmup + peak + list(reversed(cooldown))

    result = [ordered[0]]
    pool = ordered[1:]
    while pool:
        last = result[-1]
        window = pool[: min(5, len(pool))]
        best = min(
            window,
            key=lambda t: camelot_distance(last.get("camelot_key", ""), t.get("camelot_key", ""))
            + abs((last.get("bpm", 120) or 120) - (t.get("bpm", 120) or 120)) / 30.0,
        )
        result.append(best)
        pool.remove(best)
    return result


def fallback_rules(prompt: str) -> Dict[str, Any]:
    p = prompt.lower()
    criteria = {
        "playlist_name": f"AI Mix - {prompt.strip()[:30].rstrip(' ,.-').title()}",
        "bpm_min": 60, "bpm_max": 200,
        "energy_min": 0.0, "energy_max": 1.0,
        "dance_min": 0.0, "dance_max": 1.0,
        "exclude_moods": [],
        "year_min": 0, "year_max": 9999,
        "prefer_favorites": False,
        "keywords": [],
        "sort_order": "curve",
    }
    if any(w in p for w in ["boite", "boîte", "club", "soirée", "soiree", "fête", "danser", "electro"]):
        criteria.update({
            "playlist_name": "AI Mix - Boîte de Nuit",
            "bpm_min": 114, "bpm_max": 148,
            "energy_min": 0.50, "energy_max": 1.0,
            "dance_min": 0.50, "dance_max": 1.0,
            "exclude_moods": ["Mélancolique / Calme", "Chill / Détente"],
            "keywords": ["electro", "house", "dance", "techno", "club", "edm", "disco", "remix"],
        })
    elif any(w in p for w in ["conduire", "route", "dynamique", "sport", "cardio", "boost", "energie", "rock"]):
        criteria.update({
            "playlist_name": "AI Mix - Conduite Dynamique",
            "bpm_min": 102, "bpm_max": 175,
            "energy_min": 0.48, "energy_max": 1.0,
            "dance_min": 0.32, "dance_max": 1.0,
            "exclude_moods": ["Mélancolique / Calme"],
            "keywords": ["rock", "pop", "electro", "dance", "indie", "funk", "disco", "u2"],
        })
    elif any(w in p for w in ["fond", "calme", "chill", "travail", "dodo", "nuit", "doux", "relax"]):
        criteria.update({
            "playlist_name": "AI Mix - Chill & Fond Sonore",
            "bpm_min": 45, "bpm_max": 112,
            "energy_min": 0.0, "energy_max": 0.54,
            "dance_min": 0.0, "dance_max": 0.56,
            "exclude_moods": ["Club / Dance"],
            "sort_order": "energy_asc",
        })
    if any(w in p for w in ["récent", "recent", "nouveau", "moment", "2024", "2025", "2026", "2027"]):
        criteria["year_min"] = 2022
    m_dec = re.search(r"(19[789]0|20[012]0)", p)
    if m_dec:
        y = int(m_dec.group(1))
        criteria["year_min"] = y
        criteria["year_max"] = y + 9
    if any(w in p for w in ["préféré", "prefere", "favori", "top", "meilleur", "grand"]):
        criteria["prefer_favorites"] = True
    return criteria


async def parse_prompt_with_llm(prompt: str) -> Dict[str, Any]:
    if not LLM_BASE_URL:
        return fallback_rules(prompt)
    system_msg = (
        "Tu es un DJ expert. Convertis la demande en JSON strict avec ces clés : "
        "playlist_name (string court), bpm_min (int), bpm_max (int), "
        "energy_min (float 0-1), energy_max (float 0-1), dance_min (float 0-1), dance_max (float 0-1), "
        "year_min (int, 0 si aucun), year_max (int, 9999 si aucun), prefer_favorites (bool), "
        "keywords (liste de genres/artistes), sort_order ('curve', 'bpm_desc', ou 'energy_asc'). "
        "Réponds UNIQUEMENT avec le JSON."
    )
    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                f"{LLM_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {LLM_API_KEY}"},
                json={
                    "model": LLM_MODEL,
                    "messages": [
                        {"role": "system", "content": system_msg},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.3,
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"].strip()
            content = content.replace("```json", "").replace("```", "").strip()
            return json.loads(content)
    except Exception:
        return fallback_rules(prompt)


async def generate_mix(prompt: str, limit: int = 20) -> Dict[str, Any]:
    criteria = await parse_prompt_with_llm(prompt)
    all_valid = [t for t in get_all_tracks() if t.get("rating", 0) != 1 and not t.get("corrupted")]

    bpm_min = criteria.get("bpm_min", 60)
    bpm_max = criteria.get("bpm_max", 200)
    en_min = criteria.get("energy_min", 0.0)
    en_max = criteria.get("energy_max", 1.0)
    dance_min = criteria.get("dance_min", 0.0)
    dance_max = criteria.get("dance_max", 1.0)
    exclude_moods = set(criteria.get("exclude_moods", []))
    y_min = criteria.get("year_min", 0)
    y_max = criteria.get("year_max", 9999)
    prefer_fav = criteria.get("prefer_favorites", False)
    keywords = [k.lower() for k in criteria.get("keywords", [])]

    # Filtrage éliminatoire strict (évite les ballades dans Boîte de nuit / Conduite)
    filtered = []
    for t in all_valid:
        mood = t.get("mood", "")
        bpm = t.get("bpm", 0) or 0
        energy = t.get("energy", 0.5) or 0.5
        dance = t.get("danceability", 0.5) or 0.5
        if mood in exclude_moods:
            continue
        if dance < dance_min - 0.05 or dance > dance_max + 0.05:
            continue
        if energy < en_min - 0.05 or energy > en_max + 0.05:
            continue
        if bpm > 0 and (bpm < bpm_min - 8 or bpm > bpm_max + 12):
            continue
        filtered.append(t)

    # Si le filtre strict laisse très peu de pistes (< 5), on élargit légèrement sans reprendre les moods exclus
    pool = filtered if len(filtered) >= 5 else [t for t in all_valid if t.get("mood", "") not in exclude_moods]

    scored: List[tuple] = []
    for t in pool:
        # Bonus naturel pour tes titres aimés/écoutés afin de faire ressortir tes meilleurs sons
        score = float(t.get("affinity_score", 0.0)) * 0.5
        score += min(3.0, (t.get("play_count", 0) or 0) * 0.25)
        if t.get("starred"):
            score += 2.5

        bpm = t.get("bpm", 0) or 0
        energy = t.get("energy", 0.5) or 0.5
        dance = t.get("danceability", 0.5) or 0.5
        year_str = str(t.get("year", "") or "")
        year = int(year_str[:4]) if year_str[:4].isdigit() else 0
        text_blob = f"{t.get('genre','')} {t.get('artist','')} {t.get('title','')} {t.get('album','')}".lower()

        if bpm_min <= bpm <= bpm_max:
            score += 3.0
        if en_min <= energy <= en_max:
            score += 3.0
        if dance_min <= dance <= dance_max:
            score += 3.5

        if y_min > 0 or y_max < 9999:
            score += 4.0 if (y_min <= year <= y_max) else -3.0

        if prefer_fav:
            score += (t.get("play_count", 0) * 0.4) + (4.0 if t.get("starred") else 0.0)

        for kw in keywords:
            if kw in text_blob:
                score += 2.0

        scored.append((score, t))

    scored.sort(key=lambda x: x[0], reverse=True)
    selected = [t for _, t in scored[:limit]]
    selected = harmonic_and_energy_sort(selected, criteria.get("sort_order", "curve"))

    return {
        "playlist_name": criteria.get("playlist_name", "AI Mix"),
        "criteria": criteria,
        "tracks": selected,
    }


def generate_radio_for_track(track_id: int, limit: int = 20) -> Dict[str, Any]:
    seed = get_track_by_id(track_id)
    if not seed:
        return {"playlist_name": "Radio", "tracks": []}

    tracks = [
        t for t in get_all_tracks()
        if t["id"] != seed["id"] and t.get("rating", 0) != 1 and not t.get("corrupted")
    ]
    s_bpm = seed.get("bpm", 120) or 120
    s_en = seed.get("energy", 0.5) or 0.5
    s_da = seed.get("danceability", 0.5) or 0.5
    s_br = seed.get("brightness", 0.5) or 0.5
    s_genre = (seed.get("genre") or "").lower()
    s_key = seed.get("camelot_key", "")
    s_mood = seed.get("mood", "")

    scored = []
    for t in tracks:
        bpm_diff = abs((t.get("bpm", 120) or 120) - s_bpm) / 20.0
        en_diff = abs((t.get("energy", 0.5) or 0.5) - s_en) * 5.0
        da_diff = abs((t.get("danceability", 0.5) or 0.5) - s_da) * 5.0
        br_diff = abs((t.get("brightness", 0.5) or 0.5) - s_br) * 2.5
        key_diff = camelot_distance(s_key, t.get("camelot_key", "")) * 0.5
        mood_bonus = -1.5 if s_mood and t.get("mood") == s_mood else 0.0
        genre_bonus = -1.5 if s_genre and s_genre in (t.get("genre") or "").lower() else 0.0
        aff_bonus = -float(t.get("affinity_score", 0.0)) * 0.15
        dist = bpm_diff + en_diff + da_diff + br_diff + key_diff + mood_bonus + genre_bonus + aff_bonus
        scored.append((dist, t))

    scored.sort(key=lambda x: x[0])
    selected = [seed] + [t for _, t in scored[: max(1, limit - 1)]]
    selected = harmonic_and_energy_sort(selected, "curve")
    return {
        "playlist_name": f"📻 Radio - {seed.get('title', 'Mix')[:24]}",
        "tracks": selected,
    }
