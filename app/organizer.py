import os
import re
import shutil
from pathlib import Path
from typing import Dict, Any, List, Optional
import httpx
import mutagen
from mutagen.easyid3 import EasyID3
from mutagen.flac import FLAC
from mutagen.mp4 import MP4
from mutagen.oggvorbis import OggVorbis
import musicbrainzngs
from app.config import INBOX_DIR, MUSIC_DIR, ACOUSTID_API_KEY

musicbrainzngs.set_useragent("NavidromeAIStudio", "1.0", "https://localhost")

AUDIO_EXTS = {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav"}


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]', "", name or "Inconnu").strip()
    return cleaned[:100] or "Inconnu"


def read_basic_tags(file_path: str) -> Dict[str, Any]:
    audio = mutagen.File(file_path, easy=True)
    duration = 0.0
    if audio and hasattr(audio, "info") and audio.info:
        duration = float(getattr(audio.info, "length", 0.0))

    def first(key: str, default: str = "") -> str:
        if not audio or key not in audio:
            return default
        val = audio[key]
        return str(val[0]).strip() if isinstance(val, list) and val else str(val).strip()

    stem = Path(file_path).stem
    fallback_artist, fallback_title = "Artiste Inconnu", stem
    if " - " in stem:
        parts = stem.split(" - ", 1)
        fallback_artist, fallback_title = parts[0].strip(), parts[1].strip()

    return {
        "title": first("title", fallback_title),
        "artist": first("artist", fallback_artist),
        "album": first("album", "Singles"),
        "genre": first("genre", ""),
        "year": first("date", "")[:4],
        "tracknumber": first("tracknumber", "").split("/")[0],
        "duration": duration,
    }


def write_tags(file_path: str, meta: Dict[str, Any]):
    ext = Path(file_path).suffix.lower()
    try:
        if ext == ".mp3":
            try:
                audio = EasyID3(file_path)
            except Exception:
                audio = mutagen.File(file_path, easy=True)
                if audio is None:
                    return
                audio.add_tags()
            for k in ("title", "artist", "album", "genre"):
                if meta.get(k):
                    audio[k] = str(meta[k])
            if meta.get("year"):
                audio["date"] = str(meta["year"])
            if meta.get("tracknumber"):
                audio["tracknumber"] = str(meta["tracknumber"])
            audio.save()
        elif ext == ".flac":
            audio = FLAC(file_path)
            for k in ("title", "artist", "album", "genre"):
                if meta.get(k):
                    audio[k] = str(meta[k])
            if meta.get("year"):
                audio["date"] = str(meta["year"])
            if meta.get("tracknumber"):
                audio["tracknumber"] = str(meta["tracknumber"])
            audio.save()
        elif ext == ".ogg":
            audio = OggVorbis(file_path)
            for k in ("title", "artist", "album", "genre"):
                if meta.get(k):
                    audio[k] = str(meta[k])
            if meta.get("year"):
                audio["date"] = str(meta["year"])
            audio.save()
        elif ext == ".m4a":
            audio = MP4(file_path)
            if meta.get("title"):
                audio["\xa9nam"] = [str(meta["title"])]
            if meta.get("artist"):
                audio["\xa9ART"] = [str(meta["artist"])]
            if meta.get("album"):
                audio["\xa9alb"] = [str(meta["album"])]
            if meta.get("genre"):
                audio["\xa9gen"] = [str(meta["genre"])]
            if meta.get("year"):
                audio["\xa9day"] = [str(meta["year"])]
            audio.save()
    except Exception:
        pass


def identify_via_acoustid_or_mb(file_path: str, current: Dict[str, Any]) -> Dict[str, Any]:
    meta = dict(current)

    # 1) Empreinte acoustique AcoustID si clé fournie
    if ACOUSTID_API_KEY:
        try:
            import acoustid
            results = acoustid.match(ACOUSTID_API_KEY, file_path)
            for score, rec_id, title, artist in results:
                if score > 0.6 and title and artist:
                    meta["title"] = title
                    meta["artist"] = artist
                    try:
                        rec = musicbrainzngs.get_recording_by_id(
                            rec_id, includes=["releases", "tags"]
                        )["recording"]
                        releases = rec.get("release-list", [])
                        if releases:
                            rel = releases[0]
                            meta["album"] = rel.get("title", meta["album"])
                            if rel.get("date"):
                                meta["year"] = rel["date"][:4]
                        tags = rec.get("tag-list", [])
                        if tags and not meta.get("genre"):
                            meta["genre"] = tags[0].get("name", "").title()
                    except Exception:
                        pass
                    return meta
        except Exception:
            pass

    # 2) Fallback : recherche MusicBrainz par Artiste + Titre
    if meta.get("title") and meta.get("artist") != "Artiste Inconnu":
        try:
            res = musicbrainzngs.search_recordings(
                recording=meta["title"], artist=meta["artist"], limit=1
            )
            recs = res.get("recording-list", [])
            if recs:
                rec = recs[0]
                meta["title"] = rec.get("title", meta["title"])
                if rec.get("artist-credit"):
                    meta["artist"] = rec["artist-credit"][0]["artist"]["name"]
                if rec.get("release-list"):
                    rel = rec["release-list"][0]
                    meta["album"] = rel.get("title", meta["album"])
                    if rel.get("date"):
                        meta["year"] = rel["date"][:4]
        except Exception:
            pass

    return meta


async def fetch_lyrics_lrc(meta: Dict[str, Any]) -> Optional[str]:
    params = {
        "track_name": meta.get("title", ""),
        "artist_name": meta.get("artist", ""),
    }
    if meta.get("album") and meta["album"] != "Singles":
        params["album_name"] = meta["album"]
    if meta.get("duration", 0) > 0:
        params["duration"] = int(round(meta["duration"]))

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("https://lrclib.net/api/get", params=params)
            if resp.status_code == 200:
                data = resp.json()
                return data.get("syncedLyrics") or data.get("plainLyrics")
    except Exception:
        pass
    return None


async def organize_inbox() -> List[Dict[str, Any]]:
    os.makedirs(INBOX_DIR, exist_ok=True)
    os.makedirs(MUSIC_DIR, exist_ok=True)
    report: List[Dict[str, Any]] = []

    for root, _, files in os.walk(INBOX_DIR):
        for fname in files:
            ext = Path(fname).suffix.lower()
            if ext not in AUDIO_EXTS:
                continue
            src = os.path.join(root, fname)
            raw_meta = read_basic_tags(src)
            meta = identify_via_acoustid_or_mb(src, raw_meta)
            write_tags(src, meta)

            artist_dir = sanitize_filename(meta["artist"])
            album_dir = sanitize_filename(meta["album"])
            track_prefix = (
                f"{int(meta['tracknumber']):02d} - "
                if str(meta.get("tracknumber", "")).isdigit()
                else ""
            )
            dest_name = f"{track_prefix}{sanitize_filename(meta['title'])}{ext}"
            dest_folder = os.path.join(MUSIC_DIR, artist_dir, album_dir)
            os.makedirs(dest_folder, exist_ok=True)
            dest_path = os.path.join(dest_folder, dest_name)

            shutil.move(src, dest_path)

            lyrics = await fetch_lyrics_lrc(meta)
            lyrics_saved = False
            if lyrics:
                lrc_path = str(Path(dest_path).with_suffix(".lrc"))
                with open(lrc_path, "w", encoding="utf-8") as f:
                    f.write(lyrics)
                lyrics_saved = True

            report.append({
                "original": fname,
                "destination": os.path.relpath(dest_path, MUSIC_DIR),
                "artist": meta["artist"],
                "title": meta["title"],
                "album": meta["album"],
                "lyrics_found": lyrics_saved,
            })

    return report
