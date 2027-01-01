import os
import shutil
from typing import List
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.config import INBOX_DIR
from app.database import init_db, get_all_tracks
from app.organizer import organize_inbox
from app.analyzer import scan_and_analyze_library
from app.ai_dj import generate_mix
from app.navidrome import NavidromeClient

app = FastAPI(title="Navidrome AI Studio")


@app.on_event("startup")
def startup():
    init_db()
    os.makedirs(INBOX_DIR, exist_ok=True)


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


@app.get("/api/tracks")
async def list_tracks():
    return {"tracks": get_all_tracks()}


@app.post("/api/upload")
async def upload_to_inbox(files: List[UploadFile] = File(...)):
    os.makedirs(INBOX_DIR, exist_ok=True)
    saved = []
    for f in files:
        dest = os.path.join(INBOX_DIR, os.path.basename(f.filename))
        with open(dest, "wb") as out:
            shutil.copyfileobj(f.file, out)
        saved.append(f.filename)
    return {"uploaded": saved}


@app.post("/api/organize")
async def run_organizer():
    report = await organize_inbox()
    nd = NavidromeClient()
    if report and nd.is_configured():
        try:
            await nd.start_scan()
        except Exception:
            pass
    return {"processed": len(report), "items": report}


@app.post("/api/analyze")
async def run_analyzer(force: bool = False):
    stats = await scan_and_analyze_library(force=force)
    return stats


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
