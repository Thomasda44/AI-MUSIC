import json
from typing import Dict, Any, List
import httpx
from app.config import LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
from app.database import get_all_tracks


def fallback_rules(prompt: str) -> Dict[str, Any]:
    p = prompt.lower()
    criteria = {
        "playlist_name": f"AI Mix - {prompt[:28].strip().title()}",
        "bpm_min": 60,
        "bpm_max": 200,
        "energy_min": 0.0,
        "energy_max": 1.0,
        "keywords": [],
        "sort_order": "bpm_asc",
    }
    if any(w in p for w in ["conduire", "route", "dynamique", "sport", "cardio", "boost", "energie"]):
        criteria.update({"bpm_min": 115, "bpm_max": 175, "energy_min": 0.55, "energy_max": 1.0})
    elif any(w in p for w in ["boite", "boîte", "club", "soirée", "soiree", "fête", "fete", "danser", "electro"]):
        criteria.update({
            "bpm_min": 118, "bpm_max": 145, "energy_min": 0.6, "energy_max": 1.0,
            "keywords": ["electro", "house", "dance", "techno", "pop", "club", "edm"],
        })
    elif any(w in p for w in ["fond", "calme", "chill", "travail", "dodo", "nuit", "doux", "relax"]):
        criteria.update({
            "bpm_min": 50, "bpm_max": 108, "energy_min": 0.0, "energy_max": 0.5,
            "sort_order": "energy_asc",
        })
    return criteria


async def parse_prompt_with_llm(prompt: str) -> Dict[str, Any]:
    if not LLM_BASE_URL:
        return fallback_rules(prompt)

    system_msg = (
        "Tu es un DJ expert. Convertis la demande utilisateur en JSON strict avec exactement ces clés : "
        "playlist_name (string court en français), bpm_min (int), bpm_max (int), "
        "energy_min (float 0.0-1.0), energy_max (float 0.0-1.0), "
        "keywords (liste de genres/mots-clés en anglais ou français), "
        "sort_order ('bpm_asc', 'bpm_desc', ou 'energy_asc'). "
        "Réponds UNIQUEMENT avec le JSON, sans texte autour."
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
    tracks = get_all_tracks()

    bpm_min = criteria.get("bpm_min", 60)
    bpm_max = criteria.get("bpm_max", 200)
    en_min = criteria.get("energy_min", 0.0)
    en_max = criteria.get("energy_max", 1.0)
    keywords = [k.lower() for k in criteria.get("keywords", [])]

    scored: List[tuple] = []
    for t in tracks:
        score = 0.0
        bpm = t.get("bpm", 0) or 0
        energy = t.get("energy", 0.5) or 0.5
        text_blob = f"{t.get('genre','')} {t.get('artist','')} {t.get('title','')} {t.get('album','')}".lower()

        if bpm_min <= bpm <= bpm_max:
            score += 3.0
        else:
            dist = min(abs(bpm - bpm_min), abs(bpm - bpm_max))
            score += max(0.0, 2.0 - dist / 25.0)

        if en_min <= energy <= en_max:
            score += 3.0
        else:
            dist = min(abs(energy - en_min), abs(energy - en_max))
            score += max(0.0, 2.0 - dist * 4.0)

        for kw in keywords:
            if kw in text_blob:
                score += 2.0

        scored.append((score, t))

    scored.sort(key=lambda x: x[0], reverse=True)
    selected = [t for _, t in scored[:limit]]

    sort_order = criteria.get("sort_order", "bpm_asc")
    if sort_order == "bpm_desc":
        selected.sort(key=lambda t: t.get("bpm", 0), reverse=True)
    elif sort_order == "energy_asc":
        selected.sort(key=lambda t: t.get("energy", 0))
    else:
        selected.sort(key=lambda t: t.get("bpm", 0))

    return {
        "playlist_name": criteria.get("playlist_name", "AI Mix"),
        "criteria": criteria,
        "tracks": selected,
    }
