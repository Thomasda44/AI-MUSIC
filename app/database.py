import os
import sqlite3
import time
from typing import List, Dict, Any, Optional
from app.config import DATA_DIR, DB_PATH


def get_conn() -> sqlite3.Connection:
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tracks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_path TEXT UNIQUE NOT NULL,
                navidrome_id TEXT,
                title TEXT,
                artist TEXT,
                album TEXT,
                genre TEXT,
                year TEXT,
                duration REAL DEFAULT 0,
                bpm REAL DEFAULT 0,
                energy REAL DEFAULT 0,
                danceability REAL DEFAULT 0,
                brightness REAL DEFAULT 0,
                camelot_key TEXT DEFAULT '',
                mood TEXT DEFAULT '',
                analysis_version INTEGER DEFAULT 0,
                bitrate INTEGER DEFAULT 0,
                corrupted INTEGER DEFAULT 0,
                replaygain TEXT DEFAULT '',
                has_lyrics INTEGER DEFAULT 0,
                lyrics_checked_at INTEGER DEFAULT 0,
                has_cover INTEGER DEFAULT 0,
                analyzed INTEGER DEFAULT 0,
                added_at INTEGER DEFAULT 0,
                play_count INTEGER DEFAULT 0,
                skip_count INTEGER DEFAULT 0,
                starred INTEGER DEFAULT 0,
                rating INTEGER DEFAULT 0,
                affinity_score REAL DEFAULT 0.0,
                last_played_at INTEGER DEFAULT 0,
                last_skipped_at INTEGER DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS listening_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                track_id INTEGER,
                navidrome_id TEXT,
                artist TEXT,
                title TEXT,
                genre TEXT,
                event_type TEXT NOT NULL,
                duration_listened REAL DEFAULT 0,
                hour_of_day INTEGER DEFAULT 0,
                day_of_week INTEGER DEFAULT 0,
                timestamp INTEGER NOT NULL
            )
        """)
        existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(tracks)").fetchall()}
        new_cols = {
            "danceability": "REAL DEFAULT 0",
            "camelot_key": "TEXT DEFAULT ''",
            "mood": "TEXT DEFAULT ''",
            "analysis_version": "INTEGER DEFAULT 0",
            "bitrate": "INTEGER DEFAULT 0",
            "corrupted": "INTEGER DEFAULT 0",
            "replaygain": "TEXT DEFAULT ''",
            "lyrics_checked_at": "INTEGER DEFAULT 0",
            "has_cover": "INTEGER DEFAULT 0",
            "added_at": "INTEGER DEFAULT 0",
            "play_count": "INTEGER DEFAULT 0",
            "skip_count": "INTEGER DEFAULT 0",
            "starred": "INTEGER DEFAULT 0",
            "rating": "INTEGER DEFAULT 0",
            "affinity_score": "REAL DEFAULT 0.0",
            "last_played_at": "INTEGER DEFAULT 0",
            "last_skipped_at": "INTEGER DEFAULT 0",
        }
        for col, col_def in new_cols.items():
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE tracks ADD COLUMN {col} {col_def}")
        conn.commit()


def upsert_track(data: Dict[str, Any]):
    defaults = {
        "navidrome_id": None, "title": "", "artist": "", "album": "", "genre": "",
        "year": "", "duration": 0.0, "bpm": 0.0, "energy": 0.5, "danceability": 0.5,
        "brightness": 0.5, "camelot_key": "", "mood": "", "analysis_version": 0,
        "bitrate": 0, "corrupted": 0, "replaygain": "",
        "has_lyrics": 0, "has_cover": 0, "analyzed": 0, "added_at": int(time.time()),
    }
    defaults.update(data)
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO tracks (
                file_path, navidrome_id, title, artist, album, genre, year,
                duration, bpm, energy, danceability, brightness, camelot_key, mood,
                analysis_version, bitrate, corrupted, replaygain,
                has_lyrics, has_cover, analyzed, added_at
            ) VALUES (
                :file_path, :navidrome_id, :title, :artist, :album, :genre, :year,
                :duration, :bpm, :energy, :danceability, :brightness, :camelot_key, :mood,
                :analysis_version, :bitrate, :corrupted, :replaygain,
                :has_lyrics, :has_cover, :analyzed, :added_at
            )
            ON CONFLICT(file_path) DO UPDATE SET
                navidrome_id = COALESCE(excluded.navidrome_id, tracks.navidrome_id),
                title = excluded.title,
                artist = excluded.artist,
                album = excluded.album,
                genre = CASE WHEN excluded.genre != '' THEN excluded.genre ELSE tracks.genre END,
                year = CASE WHEN excluded.year != '' THEN excluded.year ELSE tracks.year END,
                duration = excluded.duration,
                bpm = CASE WHEN excluded.bpm > 0 THEN excluded.bpm ELSE tracks.bpm END,
                energy = excluded.energy,
                danceability = excluded.danceability,
                brightness = excluded.brightness,
                camelot_key = CASE WHEN excluded.camelot_key != '' THEN excluded.camelot_key ELSE tracks.camelot_key END,
                mood = CASE WHEN excluded.mood != '' THEN excluded.mood ELSE tracks.mood END,
                analysis_version = MAX(tracks.analysis_version, excluded.analysis_version),
                bitrate = CASE WHEN excluded.bitrate > 0 THEN excluded.bitrate ELSE tracks.bitrate END,
                corrupted = excluded.corrupted,
                replaygain = CASE WHEN excluded.replaygain != '' THEN excluded.replaygain ELSE tracks.replaygain END,
                has_lyrics = excluded.has_lyrics,
                has_cover = excluded.has_cover,
                analyzed = CASE WHEN excluded.analyzed = 1 THEN 1 ELSE tracks.analyzed END
        """, defaults)
        conn.commit()


def sync_navidrome_metadata(
    file_path: str,
    navidrome_id: str,
    play_count: int,
    starred: int,
    rating: int,
    title: str = "",
    artist: str = "",
) -> bool:
    clean_path = file_path.replace("\\", "/").lstrip("/")
    filename = os.path.basename(clean_path)
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE tracks
            SET navidrome_id = ?, play_count = MAX(play_count, ?), starred = ?, rating = ?
            WHERE file_path = ?
            """,
            (navidrome_id, play_count, starred, rating, clean_path),
        )
        if cur.rowcount == 0 and filename:
            cur = conn.execute(
                """
                UPDATE tracks
                SET navidrome_id = ?, play_count = MAX(play_count, ?), starred = ?, rating = ?
                WHERE file_path = ? OR file_path LIKE ?
                """,
                (navidrome_id, play_count, starred, rating, filename, f"%/{filename}"),
            )
        if cur.rowcount == 0 and title and artist:
            cur = conn.execute(
                """
                UPDATE tracks
                SET navidrome_id = ?, play_count = MAX(play_count, ?), starred = ?, rating = ?
                WHERE LOWER(title) = LOWER(?) AND LOWER(artist) = LOWER(?)
                """,
                (navidrome_id, play_count, starred, rating, title, artist),
            )
        conn.commit()
        return cur.rowcount > 0


def mark_lyrics_status(file_path: str, has_lyrics: bool):
    now = int(time.time())
    with get_conn() as conn:
        conn.execute(
            "UPDATE tracks SET has_lyrics = ?, lyrics_checked_at = ? WHERE file_path = ?",
            (1 if has_lyrics else 0, now, file_path),
        )
        conn.commit()


def record_listening_event(
    navidrome_id: str, event_type: str, duration_listened: float = 0.0
):
    now = int(time.time())
    lt = time.localtime(now)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM tracks WHERE navidrome_id = ?", (navidrome_id,)
        ).fetchone()
        if not row:
            return
        conn.execute("""
            INSERT INTO listening_events (
                track_id, navidrome_id, artist, title, genre,
                event_type, duration_listened, hour_of_day, day_of_week, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            row["id"], navidrome_id, row["artist"], row["title"], row["genre"],
            event_type, duration_listened, lt.tm_hour, lt.tm_wday, now
        ))
        if event_type == "skip":
            conn.execute(
                "UPDATE tracks SET skip_count = skip_count + 1, last_skipped_at = ? WHERE id = ?",
                (now, row["id"]),
            )
        elif event_type == "play":
            conn.execute(
                "UPDATE tracks SET play_count = play_count + 1, last_played_at = ? WHERE id = ?",
                (now, row["id"]),
            )
        conn.commit()


def update_affinity_scores(scores: Dict[int, float]):
    with get_conn() as conn:
        conn.executemany(
            "UPDATE tracks SET affinity_score = ? WHERE id = ?",
            [(score, tid) for tid, score in scores.items()],
        )
        conn.commit()


def prune_missing_tracks(valid_paths: set):
    with get_conn() as conn:
        rows = conn.execute("SELECT file_path FROM tracks").fetchall()
        for r in rows:
            if r["file_path"] not in valid_paths:
                conn.execute("DELETE FROM tracks WHERE file_path = ?", (r["file_path"],))
        conn.commit()


def get_all_tracks() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM tracks ORDER BY artist ASC, album ASC, title ASC"
        ).fetchall()
        return [dict(r) for r in rows]


def get_track_by_path(file_path: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM tracks WHERE file_path = ?", (file_path,)
        ).fetchone()
        return dict(row) if row else None


def get_track_by_id(track_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
        return dict(row) if row else None


def get_listening_events(since_ts: int = 0) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM listening_events WHERE timestamp >= ? ORDER BY timestamp DESC",
            (since_ts,),
        ).fetchall()
        return [dict(r) for r in rows]
