import asyncio
import os
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.config import MUSIC_DIR, CURRENT_ANALYSIS_VERSION
from app.database import init_db, get_all_tracks, get_track_by_id
from app.organizer import organize_music_dataset, download_missing_lyrics
from app.analyzer import scan_and_analyze_library
from app.ai_dj import generate_mix, generate_radio_for_track
from app.engine import (
    poll_now_playing_loop, periodic_playlists_loop, periodic_lyrics_loop, generate_auto_playlists
)
from app.watcher import start_smb_watcher
from app.audit import get_library_audit, get_wrapped_stats
from app.navidrome import NavidromeClient
from app.progress import TASKS

app = FastAPI(title="Navidrome AI Studio v5")
_WATCHER = None


@app.on_event("startup")
async def startup():
    global _WATCHER
    os.umask(0)
    init_db()
    loop = asyncio.get_running_loop()
    _WATCHER = start_smb_watcher(loop)
    asyncio.create_task(poll_now_playing_loop())
    asyncio.create_task(periodic_playlists_loop())
    asyncio.create_task(periodic_lyrics_loop())


class MixRequest(BaseModel):
    prompt: str
    limit: int = 20
    push_to_navidrome: bool = True


class RadioRequest(BaseModel):
    track_id: int
    limit: int = 20
    push_to_navidrome: bool = True


@app.get("/api/status")
async def get_status():
    nd = NavidromeClient()
    nd_ok = await nd.ping() if nd.is_configured() else False
    tracks = get_all_tracks()
    return {
        "navidrome_connected": nd_ok,
        "tracks_count": len(tracks),
        "synced_count": sum(1 for t in tracks if t.get("navidrome_id")),
        "v5_analyzed_count": sum(1 for t in tracks if t.get("analysis_version", 0) >= CURRENT_ANALYSIS_VERSION),
        "lyrics_count": sum(1 for t in tracks if t["has_lyrics"] == 1),
        "watcher_active": _WATCHER is not None,
    }


@app.get("/api/progress")
async def get_progress():
    return TASKS


@app.get("/api/tracks")
async def list_tracks():
    return {"tracks": get_all_tracks()}


@app.post("/api/organize")
async def run_organizer():
    if TASKS["organize"]["running"]:
        return {"status": "already_running"}
    asyncio.create_task(organize_music_dataset())
    return {"status": "started"}


@app.post("/api/analyze")
async def run_analyzer(force: bool = False):
    if TASKS["analyze"]["running"]:
        return {"status": "already_running"}
    asyncio.create_task(scan_and_analyze_library(force=force))
    return {"status": "started"}


@app.post("/api/lyrics")
async def run_lyrics(force: bool = False):
    if TASKS["lyrics"]["running"]:
        return {"status": "already_running"}
    asyncio.create_task(download_missing_lyrics(force=force))
    return {"status": "started"}


@app.post("/api/auto-playlists")
async def run_auto_playlists():
    if TASKS["playlists"]["running"]:
        return {"status": "already_running"}
    asyncio.create_task(generate_auto_playlists())
    return {"status": "started"}


@app.post("/api/ai-dj")
async def create_ai_mix(req: MixRequest):
    if not req.prompt.strip():
        raise HTTPException(status_code=400, detail="Le prompt est vide.")
    mix = await generate_mix(req.prompt, limit=req.limit)
    pushed = False
    song_ids = [t["navidrome_id"] for t in mix["tracks"] if t.get("navidrome_id")]
    if req.push_to_navidrome and song_ids:
        nd = NavidromeClient()
        res = await nd.create_or_replace_playlist(mix["playlist_name"], song_ids)
        pushed = res is not None
    return {
        "playlist_name": mix["playlist_name"],
        "criteria": mix["criteria"],
        "tracks": mix["tracks"],
        "pushed_to_navidrome": pushed,
        "pushed_count": len(song_ids),
    }


@app.post("/api/radio")
async def create_radio(req: RadioRequest):
    mix = generate_radio_for_track(req.track_id, limit=req.limit)
    pushed = False
    song_ids = [t["navidrome_id"] for t in mix["tracks"] if t.get("navidrome_id")]
    if req.push_to_navidrome and song_ids:
        nd = NavidromeClient()
        res = await nd.create_or_replace_playlist(mix["playlist_name"], song_ids)
        pushed = res is not None
    return {
        "playlist_name": mix["playlist_name"],
        "tracks": mix["tracks"],
        "pushed_to_navidrome": pushed,
        "pushed_count": len(song_ids),
    }


@app.get("/api/audit")
async def library_audit():
    return get_library_audit()


@app.delete("/api/tracks/{track_id}")
async def delete_duplicate_track(track_id: int):
    t = get_track_by_id(track_id)
    if not t:
        raise HTTPException(status_code=404, detail="Introuvable")
    full_path = os.path.join(MUSIC_DIR, t["file_path"])
    if os.path.exists(full_path):
        os.remove(full_path)
    return {"deleted": t["file_path"]}


@app.get("/api/wrapped")
async def wrapped(days: int = 30):
    return get_wrapped_stats(days=days)


app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def serve_index():
    return FileResponse("static/index.html")
