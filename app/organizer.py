import asyncio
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
from app.config import MUSIC_DIR, ACOUSTID_API_KEY
from app.navidrome import NavidromeClient
from app.progress import start_task, update_task, finish_task

musicbrainzngs.set_useragent("NavidromeAIStudio", "2.1", "https://localhost")

AUDIO_EXTS = {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav"}


def open_permissions(path: str, is_dir: bool = False):
    """Donne les droits lecture/écriture à tous pour ne jamais bloquer Samba (SMB)."""
    try:
        os.chmod(path, 0o777 if is_dir else 0o666)
    except Exception:
        pass


def ensure_dir_open(path: str):
    os.makedirs(path, exist_ok=True)
    open_permissions(path, is_dir=True)
    parent = os.path.dirname(path)
    if parent and os.path.abspath(parent) != os.path.abspath(MUSIC_DIR):
        open_permissions(parent, is_dir=True)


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

    raw_title = first("title", "")
    raw_artist = first("artist", "")
    raw_album = first("album", "")
    has_complete_tags = bool(raw_title and raw_artist and raw_album)

    stem = Path(file_path).stem
    fallback_artist, fallback_title = "Artiste Inconnu", stem
    if " - " in stem:
        parts = stem.split(" - ", 1)
        fallback_artist, fallback_title = parts[0].strip(), parts[1].strip()

    return {
        "title": raw_title or fallback_title,
        "artist": raw_artist or fallback_artist,
        "album": raw_album or "Singles",
        "genre": first("genre", ""),
        "year": first("date", "")[:4],
        "tracknumber": first("tracknumber", "").split("/")[0],
        "duration": duration,
        "has_complete_tags": has_complete_tags,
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


def cleanup_empty_dirs(root_dir: str):
    for current_root, dirs, files in os.walk(root_dir, topdown=False):
        if os.path.abspath(current_root) == os.path.abspath(root_dir):
            continue
        if ".zfs" in current_root.split(os.sep):
            continue
        if not dirs and not files:
            try:
                os.rmdir(current_root)
            except Exception:
                pass


async def organize_music_dataset():
    os.umask(0)
    os.makedirs(MUSIC_DIR, exist_ok=True)

    audio_files: List[str] = []
    for root, dirs, files in os.walk(MUSIC_DIR):
        dirs[:] = [d for d in dirs if d != ".zfs"]
        for fname in files:
            if Path(fname).suffix.lower() in AUDIO_EXTS:
                audio_files.append(os.path.join(root, fname))

    total = len(audio_files)
    start_task("organize", total, f"Rangement de {total} fichier(s) dans /music...")

    if total == 0:
        finish_task("organize", "Aucun fichier audio trouvé dans /music.")
        return

    moved_count = 0
    lyrics_count = 0
    skipped_meta = 0

    try:
        for idx, src in enumerate(audio_files, start=1):
            fname = os.path.basename(src)
            update_task("organize", idx - 1, total, f"Traitement ({idx}/{total}) : {fname}")

            if not os.path.exists(src):
                continue

            raw_meta = await asyncio.to_thread(read_basic_tags, src)
            if raw_meta.get("has_complete_tags"):
                meta = raw_meta
                skipped_meta += 1
            else:
                meta = await asyncio.to_thread(identify_via_acoustid_or_mb, src, raw_meta)
                await asyncio.to_thread(write_tags, src, meta)

            ext = Path(src).suffix.lower()
            artist_dir = sanitize_filename(meta["artist"])
            album_dir = sanitize_filename(meta["album"])
            track_prefix = (
                f"{int(meta['tracknumber']):02d} - "
                if str(meta.get("tracknumber", "")).isdigit()
                else ""
            )
            dest_name = f"{track_prefix}{sanitize_filename(meta['title'])}{ext}"
            dest_folder = os.path.join(MUSIC_DIR, artist_dir, album_dir)
            ensure_dir_open(dest_folder)
            dest_path = os.path.join(dest_folder, dest_name)

            if os.path.abspath(src) != os.path.abspath(dest_path):
                old_lrc = str(Path(src).with_suffix(".lrc"))
                shutil.move(src, dest_path)
                moved_count += 1
                if os.path.exists(old_lrc):
                    new_lrc = str(Path(dest_path).with_suffix(".lrc"))
                    shutil.move(old_lrc, new_lrc)
                    open_permissions(new_lrc, is_dir=False)

            open_permissions(dest_path, is_dir=False)

            lrc_path = str(Path(dest_path).with_suffix(".lrc"))
            if not os.path.exists(lrc_path):
                lyrics = await fetch_lyrics_lrc(meta)
                if lyrics:
                    with open(lrc_path, "w", encoding="utf-8") as f:
                        f.write(lyrics)
                    open_permissions(lrc_path, is_dir=False)
                    lyrics_count += 1

            update_task("organize", idx, total, f"OK ({idx}/{total}) : {meta['artist']} - {meta['title']}")

        cleanup_empty_dirs(MUSIC_DIR)

        nd = NavidromeClient()
        if nd.is_configured():
            try:
                await nd.start_scan()
            except Exception:
                pass

        finish_task(
            "organize",
            f"Terminé ! {total} fichiers traités ({skipped_meta} déjà tagués sautés), {moved_count} rangé(s), {lyrics_count} parole(s) téléchargée(s).",
        )
    except Exception as e:
        finish_task("organize", f"Erreur pendant le rangement : {e}", error=str(e))
