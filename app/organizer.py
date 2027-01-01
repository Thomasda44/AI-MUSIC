import asyncio
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, Any, List, Optional
import httpx
import mutagen
from mutagen.easyid3 import EasyID3
from mutagen.id3 import ID3, APIC, TXXX
from mutagen.flac import FLAC, Picture
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggvorbis import OggVorbis
import musicbrainzngs
from app.config import MUSIC_DIR, ACOUSTID_API_KEY
from app.database import get_track_by_path, mark_lyrics_status
from app.navidrome import NavidromeClient
from app.progress import start_task, update_task, finish_task

musicbrainzngs.set_useragent("NavidromeAIStudio", "4.0", "https://localhost")

AUDIO_EXTS = {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav"}


def open_permissions(path: str, is_dir: bool = False):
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


def has_embedded_cover(file_path: str) -> bool:
    ext = Path(file_path).suffix.lower()
    try:
        if ext == ".mp3":
            tags = ID3(file_path)
            return any(k.startswith("APIC") for k in tags.keys())
        elif ext == ".flac":
            return len(FLAC(file_path).pictures) > 0
        elif ext == ".m4a":
            return "covr" in MP4(file_path)
    except Exception:
        pass
    return False


def embed_cover_art(file_path: str, img_bytes: bytes):
    ext = Path(file_path).suffix.lower()
    try:
        if ext == ".mp3":
            tags = ID3(file_path)
            tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=img_bytes))
            tags.save(file_path)
        elif ext == ".flac":
            audio = FLAC(file_path)
            pic = Picture()
            pic.type = 3
            pic.mime = "image/jpeg"
            pic.data = img_bytes
            audio.add_picture(pic)
            audio.save()
        elif ext == ".m4a":
            audio = MP4(file_path)
            audio["covr"] = [MP4Cover(img_bytes, imageformat=MP4Cover.FORMAT_JPEG)]
            audio.save()
    except Exception:
        pass


def compute_and_write_replaygain(file_path: str) -> str:
    try:
        cmd = [
            "ffmpeg", "-hide_banner", "-nostats", "-i", file_path,
            "-af", "ebur128=framelog=quiet", "-f", "null", "-"
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
        m = re.search(r"I:\s+(-?\d+\.\d+)\s+LUFS", res.stderr)
        if not m:
            return ""
        lufs = float(m.group(1))
        gain = round(-18.0 - lufs, 2)
        gain_str = f"{gain:+.2f} dB"
        ext = Path(file_path).suffix.lower()
        if ext == ".mp3":
            tags = ID3(file_path)
            tags.add(TXXX(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text=gain_str))
            tags.save(file_path)
        elif ext == ".flac":
            audio = FLAC(file_path)
            audio["REPLAYGAIN_TRACK_GAIN"] = gain_str
            audio.save()
        return gain_str
    except Exception:
        return ""


def read_basic_tags(file_path: str) -> Dict[str, Any]:
    audio = mutagen.File(file_path, easy=True)
    duration = 0.0
    bitrate = 0
    if audio and hasattr(audio, "info") and audio.info:
        duration = float(getattr(audio.info, "length", 0.0))
        bitrate = int(getattr(audio.info, "bitrate", 0) or 0) // 1000

    def first(key: str, default: str = "") -> str:
        if not audio or key not in audio:
            return default
        val = audio[key]
        return str(val[0]).strip() if isinstance(val, list) and val else str(val).strip()

    raw_title = first("title", "")
    raw_artist = first("artist", "")
    raw_album = first("album", "")
    raw_genre = first("genre", "")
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
        "genre": raw_genre,
        "year": first("date", "")[:4],
        "tracknumber": first("tracknumber", "").split("/")[0],
        "duration": duration,
        "bitrate": bitrate,
        "has_complete_tags": has_complete_tags,
        "release_id": "",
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


def identify_and_enrich(file_path: str, current: Dict[str, Any]) -> Dict[str, Any]:
    meta = dict(current)

    if ACOUSTID_API_KEY and not current.get("has_complete_tags"):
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
                            meta["release_id"] = rel.get("id", "")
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
                if not current.get("has_complete_tags"):
                    meta["title"] = rec.get("title", meta["title"])
                    if rec.get("artist-credit"):
                        meta["artist"] = rec["artist-credit"][0]["artist"]["name"]
                if rec.get("release-list"):
                    rel = rec["release-list"][0]
                    meta["release_id"] = rel.get("id", "")
                    if not current.get("has_complete_tags"):
                        meta["album"] = rel.get("title", meta["album"])
                    if rel.get("date") and not meta.get("year"):
                        meta["year"] = rel["date"][:4]
                if not meta.get("genre") and rec.get("tag-list"):
                    meta["genre"] = rec["tag-list"][0].get("name", "").title()
        except Exception:
            pass

    return meta


async def fetch_cover_hd(release_id: str) -> Optional[bytes]:
    if not release_id:
        return None
    url = f"https://coverartarchive.org/release/{release_id}/front-500"
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code == 200 and resp.content:
                return resp.content
    except Exception:
        pass
    return None


async def fetch_lyrics_lrc(meta: Dict[str, Any]) -> Optional[str]:
    """Télécharge les paroles synchronisées (.lrc) via LRCLIB : /api/get puis secours /api/search."""
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    if not title or artist == "Artiste Inconnu":
        return None

    params = {"track_name": title, "artist_name": artist}
    if meta.get("album") and meta["album"] != "Singles":
        params["album_name"] = meta["album"]
    if meta.get("duration", 0) > 0:
        params["duration"] = int(round(meta["duration"]))

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("https://lrclib.net/api/get", params=params)
            if resp.status_code == 200:
                data = resp.json()
                lrc = data.get("syncedLyrics") or data.get("plainLyrics")
                if lrc:
                    return lrc

            # Secours par recherche souple (nettoie feat., remix, parenthèses)
            clean_title = re.sub(r"\s*[\(\[].*?[\)\]]", "", title).strip()
            clean_artist = re.split(r"[,&]|feat\.?|ft\.?", artist, flags=re.I)[0].strip()
            search_resp = await client.get(
                "https://lrclib.net/api/search",
                params={"track_name": clean_title or title, "artist_name": clean_artist or artist},
            )
            if search_resp.status_code == 200:
                items = search_resp.json()
                if isinstance(items, list) and items:
                    # Privilégie les paroles synchronisées
                    for it in items:
                        if it.get("syncedLyrics"):
                            return it["syncedLyrics"]
                    for it in items:
                        if it.get("plainLyrics"):
                            return it["plainLyrics"]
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


async def process_single_file(src: str) -> Dict[str, Any]:
    os.umask(0)
    if not os.path.exists(src):
        return {"moved": False, "lyrics": False, "skipped_meta": True, "dest": src}

    raw_meta = await asyncio.to_thread(read_basic_tags, src)
    need_mb = (not raw_meta.get("has_complete_tags")) or (not raw_meta.get("genre"))
    if need_mb:
        meta = await asyncio.to_thread(identify_and_enrich, src, raw_meta)
        await asyncio.to_thread(write_tags, src, meta)
        skipped_meta = False
    else:
        meta = raw_meta
        skipped_meta = True

    if not await asyncio.to_thread(has_embedded_cover, src) and meta.get("release_id"):
        img = await fetch_cover_hd(meta["release_id"])
        if img:
            await asyncio.to_thread(embed_cover_art, src, img)

    await asyncio.to_thread(compute_and_write_replaygain, src)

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

    moved = False
    if os.path.abspath(src) != os.path.abspath(dest_path):
        old_lrc = str(Path(src).with_suffix(".lrc"))
        shutil.move(src, dest_path)
        moved = True
        if os.path.exists(old_lrc):
            new_lrc = str(Path(dest_path).with_suffix(".lrc"))
            shutil.move(old_lrc, new_lrc)
            open_permissions(new_lrc, is_dir=False)

    open_permissions(dest_path, is_dir=False)

    lyrics_dl = False
    lrc_path = str(Path(dest_path).with_suffix(".lrc"))
    if not os.path.exists(lrc_path):
        lyrics = await fetch_lyrics_lrc(meta)
        if lyrics:
            with open(lrc_path, "w", encoding="utf-8") as f:
                f.write(lyrics)
            open_permissions(lrc_path, is_dir=False)
            lyrics_dl = True

    return {
        "moved": moved,
        "lyrics": lyrics_dl,
        "skipped_meta": skipped_meta,
        "dest": dest_path,
        "meta": meta,
    }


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
            res = await process_single_file(src)
            if res["moved"]:
                moved_count += 1
            if res["lyrics"]:
                lyrics_count += 1
            if res["skipped_meta"]:
                skipped_meta += 1
            m = res.get("meta", {})
            update_task("organize", idx, total, f"OK ({idx}/{total}) : {m.get('artist','')} - {m.get('title', fname)}")

        cleanup_empty_dirs(MUSIC_DIR)

        nd = NavidromeClient()
        if nd.is_configured():
            try:
                await nd.start_scan()
            except Exception:
                pass

        finish_task(
            "organize",
            f"Terminé ! {total} traités ({skipped_meta} déjà tagués), {moved_count} rangés, {lyrics_count} paroles. ReplayGain & SMB OK.",
        )
    except Exception as e:
        finish_task("organize", f"Erreur pendant le rangement : {e}", error=str(e))


async def download_missing_lyrics(force: bool = False):
    """Scanne tout /music et télécharge automatiquement les fichiers .lrc manquants."""
    os.umask(0)
    os.makedirs(MUSIC_DIR, exist_ok=True)
    now = int(time.time())
    retry_delay = 14 * 86400  # Ne retente pas les introuvables avant 14 jours sauf si force=True

    missing_files: List[tuple] = []
    for root, dirs, files in os.walk(MUSIC_DIR):
        dirs[:] = [d for d in dirs if d != ".zfs"]
        for fname in files:
            if Path(fname).suffix.lower() in AUDIO_EXTS:
                full_path = os.path.join(root, fname)
                lrc_path = str(Path(full_path).with_suffix(".lrc"))
                rel_path = os.path.relpath(full_path, MUSIC_DIR).replace("\\", "/")
                if os.path.exists(lrc_path):
                    continue
                existing = get_track_by_path(rel_path)
                if not force and existing and (now - (existing.get("lyrics_checked_at", 0) or 0)) < retry_delay:
                    continue
                missing_files.append((full_path, rel_path, lrc_path))

    total = len(missing_files)
    start_task("lyrics", total, f"Recherche des paroles manquantes ({total} titres)...")

    if total == 0:
        finish_task("lyrics", "Toutes les paroles disponibles sont déjà téléchargées !")
        return

    found = 0
    try:
        for idx, (full_path, rel_path, lrc_path) in enumerate(missing_files, start=1):
            meta = await asyncio.to_thread(read_basic_tags, full_path)
            update_task("lyrics", idx - 1, total, f"Paroles ({idx}/{total}) : {meta['artist']} - {meta['title']}")
            lyrics = await fetch_lyrics_lrc(meta)
            if lyrics:
                with open(lrc_path, "w", encoding="utf-8") as f:
                    f.write(lyrics)
                open_permissions(lrc_path, is_dir=False)
                mark_lyrics_status(rel_path, True)
                found += 1
            else:
                mark_lyrics_status(rel_path, False)
            update_task("lyrics", idx, total, f"Paroles ({idx}/{total}) : {found} trouvée(s)")
            await asyncio.sleep(0.25)

        if found > 0:
            nd = NavidromeClient()
            if nd.is_configured():
                try:
                    await nd.start_scan()
                except Exception:
                    pass

        finish_task("lyrics", f"Terminé ! {found} fichier(s) .lrc téléchargé(s) sur {total} vérifiés.")
    except Exception as e:
        finish_task("lyrics", f"Erreur paroles : {e}", error=str(e))
