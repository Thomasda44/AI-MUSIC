import os
import sqlite3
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
                brightness REAL DEFAULT 0,
                has_lyrics INTEGER DEFAULT 0,
                analyzed INTEGER DEFAULT 0
            )
        """)
        conn.commit()


def upsert_track(data: Dict[str, Any]):
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO tracks (
                file_path, navidrome_id, title, artist, album, genre, year,
                duration, bpm, energy, brightness, has_lyrics, analyzed
            ) VALUES (
                :file_path, :navidrome_id, :title, :artist, :album, :genre, :year,
                :duration, :bpm, :energy, :brightness, :has_lyrics, :analyzed
            )
            ON CONFLICT(file_path) DO UPDATE SET
                navidrome_id = COALESCE(excluded.navidrome_id, tracks.navidrome_id),
                title = excluded.title,
                artist = excluded.artist,
                album = excluded.album,
                genre = excluded.genre,
                year = excluded.year,
                duration = excluded.duration,
                bpm = CASE WHEN excluded.bpm > 0 THEN excluded.bpm ELSE tracks.bpm END,
                energy = CASE WHEN excluded.energy > 0 THEN excluded.energy ELSE tracks.energy END,
                brightness = CASE WHEN excluded.brightness > 0 THEN excluded.brightness ELSE tracks.brightness END,
                has_lyrics = excluded.has_lyrics,
                analyzed = CASE WHEN excluded.analyzed = 1 THEN 1 ELSE tracks.analyzed END
        """, data)
        conn.commit()


def update_navidrome_id(file_path: str, navidrome_id: str):
    with get_conn() as conn:
        conn.execute(
            "UPDATE tracks SET navidrome_id = ? WHERE file_path = ?",
            (navidrome_id, file_path),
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
