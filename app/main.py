import asyncio
import os
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.database import init_db, get_all_tracks
from app.organizer import organize_music_dataset
from app.analyzer import scan_and_analyze_library
from app.ai_dj import generate_mix
from app.navidrome import NavidromeClient
from app.progress import TASKS

app = FastAPI(title="Navidrome AI Studio")


@app.on_event("startup")
def startup():
    os.umask(0)
    init_db()


class MixRequest(BaseModel):
    prompt: str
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
        "analyzed_count": sum(1 for t in tracks if t["analyzed"] == 1),
        "lyrics_count": sum(1 for t in tracks if t["has_lyrics"] == 1),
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


@app.post("/api/ai-dj")
async def create_ai_mix(req: MixRequest):
    if not req.prompt.strip():
        raise HTTPException(status_code=400, detail="Le prompt est vide.")
    mix = await generate_mix(req.prompt, limit=req.limit)
    navidrome_playlist = None
    if req.push_to_navidrome:
        song_ids = [t["navidrome_id"] for t in mix["tracks"] if t.get("navidrome_id")]
        if song_ids:
            nd = NavidromeClient()
            navidrome_playlist = await nd.create_playlist(mix["playlist_name"], song_ids)
    return {
        "playlist_name": mix["playlist_name"],
        "criteria": mix["criteria"],
        "tracks": mix["tracks"],
        "pushed_to_navidrome": navidrome_playlist is not None,
    }


app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def serve_index():
    return FileResponse("static/index.html")
