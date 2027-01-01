import asyncio
import os
import time
from pathlib import Path
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from app.config import MUSIC_DIR, AUTO_WATCH_SMB
from app.organizer import AUDIO_EXTS, process_single_file
from app.analyzer import analyze_single_file
from app.navidrome import NavidromeClient


class MusicEventHandler(FileSystemEventHandler):
    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop
        self.recent: dict = {}

    def on_created(self, event):
        if event.is_directory:
            return
        path = event.src_path
        if ".zfs" in path.split(os.sep):
            return
        if Path(path).suffix.lower() not in AUDIO_EXTS:
            return
        now = time.time()
        if path in self.recent and (now - self.recent[path]) < 10:
            return
        self.recent[path] = now
        asyncio.run_coroutine_threadsafe(self._handle_new_file(path), self.loop)

    async def _handle_new_file(self, path: str):
        # Attend la fin de la copie SMB
        await asyncio.sleep(4)
        if not os.path.exists(path):
            return
        try:
            res = await process_single_file(path)
            dest = res.get("dest", path)
            if os.path.exists(dest):
                await analyze_single_file(dest)
            nd = NavidromeClient()
            if nd.is_configured():
                await nd.start_scan()
        except Exception:
            pass


def start_smb_watcher(loop: asyncio.AbstractEventLoop):
    if not AUTO_WATCH_SMB or not os.path.exists(MUSIC_DIR):
        return None
    observer = Observer()
    observer.schedule(MusicEventHandler(loop), MUSIC_DIR, recursive=True)
    observer.daemon = True
    observer.start()
    return observer
