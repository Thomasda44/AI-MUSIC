import os

NAVIDROME_URL = os.getenv("NAVIDROME_URL", "").rstrip("/")
NAVIDROME_USER = os.getenv("NAVIDROME_USER", "")
NAVIDROME_PASS = os.getenv("NAVIDROME_PASS", "")

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").rstrip("/")
LLM_API_KEY = os.getenv("LLM_API_KEY", "ollama")
LLM_MODEL = os.getenv("LLM_MODEL", "qwen2.5:7b")

ACOUSTID_API_KEY = os.getenv("ACOUSTID_API_KEY", "")

MUSIC_DIR = os.getenv("MUSIC_DIR", "/music")
DATA_DIR = os.getenv("DATA_DIR", "/data")
DB_PATH = os.path.join(DATA_DIR, "library.db")

AUTO_WATCH_SMB = os.getenv("AUTO_WATCH_SMB", "true").lower() == "true"
AUTO_PLAYLIST_HOURS = int(os.getenv("AUTO_PLAYLIST_HOURS", "6"))
AUTO_LYRICS_HOURS = int(os.getenv("AUTO_LYRICS_HOURS", "24"))

CURRENT_ANALYSIS_VERSION = 5
