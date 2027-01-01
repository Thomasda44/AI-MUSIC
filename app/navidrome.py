import hashlib
import secrets
from typing import List, Dict, Any, Optional
import httpx
from app.config import NAVIDROME_URL, NAVIDROME_USER, NAVIDROME_PASS


class NavidromeClient:
    def __init__(self):
        self.base_url = NAVIDROME_URL
        self.user = NAVIDROME_USER
        self.password = NAVIDROME_PASS

    def is_configured(self) -> bool:
        return bool(self.base_url and self.user and self.password)

    def _auth_params(self) -> Dict[str, str]:
        salt = secrets.token_hex(6)
        token = hashlib.md5(f"{self.password}{salt}".encode("utf-8")).hexdigest()
        return {
            "u": self.user,
            "t": token,
            "s": salt,
            "v": "1.16.1",
            "c": "NavidromeAIStudio",
            "f": "json",
        }

    async def _get(self, endpoint: str, extra: Dict[str, Any] = None) -> Dict[str, Any]:
        if not self.is_configured():
            raise RuntimeError("Navidrome n'est pas configuré")
        params = self._auth_params()
        if extra:
            params.update(extra)
        url = f"{self.base_url}/rest/{endpoint}"
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json().get("subsonic-response", {})
            if data.get("status") != "ok":
                err = data.get("error", {}).get("message", "Erreur Navidrome inconnue")
                raise RuntimeError(f"Navidrome API: {err}")
            return data

    async def ping(self) -> bool:
        try:
            await self._get("ping")
            return True
        except Exception:
            return False

    async def start_scan(self) -> Dict[str, Any]:
        return await self._get("startScan")

    async def get_now_playing(self) -> List[Dict[str, Any]]:
        try:
            data = await self._get("getNowPlaying")
            return data.get("nowPlaying", {}).get("entry", [])
        except Exception:
            return []

    async def fetch_all_songs(self) -> List[Dict[str, Any]]:
        songs: List[Dict[str, Any]] = []
        offset = 0
        batch = 500
        while True:
            data = await self._get(
                "search3",
                {
                    "query": "",
                    "artistCount": 0,
                    "albumCount": 0,
                    "songCount": batch,
                    "songOffset": offset,
                },
            )
            chunk = data.get("searchResult3", {}).get("song", [])
            if not chunk:
                break
            songs.extend(chunk)
            if len(chunk) < batch:
                break
            offset += batch
        return songs

    async def get_playlists(self) -> List[Dict[str, Any]]:
        try:
            data = await self._get("getPlaylists")
            return data.get("playlists", {}).get("playlist", [])
        except Exception:
            return []

    async def delete_playlist(self, playlist_id: str):
        try:
            await self._get("deletePlaylist", {"id": playlist_id})
        except Exception:
            pass

    async def create_or_replace_playlist(self, name: str, song_ids: List[str]) -> Optional[Dict[str, Any]]:
        if not self.is_configured() or not song_ids:
            return None
        # Supprime l'ancienne playlist du même nom pour éviter les doublons dans Symfonium
        existing = await self.get_playlists()
        for pl in existing:
            if pl.get("name") == name:
                await self.delete_playlist(pl["id"])

        params = list(self._auth_params().items())
        params.append(("name", name))
        for sid in song_ids:
            params.append(("songId", sid))
        url = f"{self.base_url}/rest/createPlaylist"
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json().get("subsonic-response", {})
            if data.get("status") != "ok":
                err = data.get("error", {}).get("message", "Erreur création playlist")
                raise RuntimeError(err)
            return data.get("playlist", {})
