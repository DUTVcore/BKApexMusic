"""Quản lý `catalog.json` - file chỉ mục kho nhạc nằm trong folder Drive.

App Flutter chỉ cần đọc file này để hiển thị toàn bộ kho nhạc mà không phải
quét lại cả folder. Cấu trúc:

{
  "version": 1,
  "updated_at": "2026-11-06T10:00:00+00:00",
  "songs": [
    {
      "id": "youtube:dQw4w9WgXcQ",      # khóa duy nhất, dùng để chống trùng
      "title": "...",
      "artist": "...",
      "duration": 213,                  # giây, có thể null
      "source": "youtube",              # youtube | tiktok | soundcloud | drive
      "source_url": "https://...",
      "thumbnail_url": "https://...",
      "drive_file_id": "...",
      "file_name": "Artist - Title.mp3",
      "size": 5123456,
      "added_at": "2026-11-06T10:00:00+00:00"
    }
  ]
}
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from drive_client import DriveClient

log = logging.getLogger(__name__)

CATALOG_NAME = "catalog.json"
CATALOG_VERSION = 1


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Catalog:
    def __init__(self, drive: DriveClient, cache_path: Path):
        self.drive = drive
        self.cache_path = cache_path
        self.file_id: str | None = None
        self.songs: list[dict[str, Any]] = []
        self.favorites: list[str] = []
        self.playlists: list[dict[str, Any]] = []
        self._ids: set[str] = set()

    # ------------------------------------------------------------- load/save
    def load(self) -> "Catalog":
        self.file_id = self.drive.find_file(CATALOG_NAME)
        data: dict[str, Any] = {}
        if self.file_id:
            try:
                data = self.drive.download_json(self.file_id)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                log.error("catalog.json trên Drive bị hỏng (%s) - sẽ dựng lại bằng lệnh sync", exc)
                data = {}
        self.songs = list(data.get("songs", []))
        self._ids = {s["id"] for s in self.songs if "id" in s}
        self.favorites = [
            sid for sid in data.get("favorites", []) if isinstance(sid, str) and sid in self._ids
        ]
        self.playlists = [
            pl for pl in data.get("playlists", []) if isinstance(pl, dict) and pl.get("id")
        ]
        log.info("Catalog hiện có %d bài", len(self.songs))
        return self

    def save(self) -> None:
        # Dọn các song_id không còn tồn tại trong favorites / playlists
        self.favorites = [sid for sid in self.favorites if sid in self._ids]
        for pl in self.playlists:
            pl["song_ids"] = [sid for sid in pl.get("song_ids", []) if sid in self._ids]

        payload = {
            "version": CATALOG_VERSION,
            "updated_at": now_iso(),
            "songs": self.songs,
            "favorites": self.favorites,
            "playlists": self.playlists,
        }
        self.file_id = self.drive.upload_json(CATALOG_NAME, payload, self.file_id)
        self.cache_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # ------------------------------------------------------- favorites/playlists
    def toggle_favorite(self, song_id: str) -> bool:
        if song_id not in self._ids:
            raise KeyError(f"Không tìm thấy bài hát: {song_id}")
        if song_id in self.favorites:
            self.favorites.remove(song_id)
            return False
        self.favorites.append(song_id)
        return True

    def create_playlist(self, name: str) -> dict[str, Any]:
        clean = name.strip()
        if not clean:
            raise ValueError("Tên playlist không được để trống.")
        pl = {
            "id": f"pl:{uuid.uuid4().hex[:8]}",
            "name": clean,
            "song_ids": [],
            "created_at": now_iso(),
        }
        self.playlists.append(pl)
        return pl

    def find_or_create_playlist(self, name: str) -> dict[str, Any]:
        clean = name.strip()
        if not clean:
            raise ValueError("Tên playlist không được để trống.")
        for pl in self.playlists:
            if (pl.get("name") or "").strip().lower() == clean.lower():
                return pl
        return self.create_playlist(clean)

    def delete_playlist(self, playlist_id: str) -> bool:
        before = len(self.playlists)
        self.playlists = [p for p in self.playlists if p.get("id") != playlist_id]
        return len(self.playlists) < before

    def set_playlist_song(self, playlist_id: str, song_id: str, present: bool) -> dict[str, Any]:
        if song_id not in self._ids:
            raise KeyError(f"Không tìm thấy bài hát: {song_id}")
        for pl in self.playlists:
            if pl.get("id") == playlist_id:
                ids: list[str] = list(pl.get("song_ids", []))
                if present and song_id not in ids:
                    ids.append(song_id)
                elif not present and song_id in ids:
                    ids.remove(song_id)
                pl["song_ids"] = ids
                return pl
        raise KeyError(f"Không tìm thấy playlist: {playlist_id}")

    def update_song_metadata(
        self,
        song_id: str,
        title: str | None = None,
        artist: str | None = None,
        thumbnail_url: str | None = None,
    ) -> dict[str, Any]:
        for s in self.songs:
            if s.get("id") == song_id or s.get("drive_file_id") == song_id:
                if title is not None and title.strip():
                    s["title"] = title.strip()
                if artist is not None:
                    s["artist"] = artist.strip()
                if thumbnail_url is not None:
                    s["thumbnail_url"] = thumbnail_url.strip() or None
                return s
        raise KeyError(f"Không tìm thấy bài hát: {song_id}")

    # ----------------------------------------------------------------- query
    def has(self, song_id: str) -> bool:
        return song_id in self._ids

    def add(self, entry: dict[str, Any]) -> None:
        if entry["id"] in self._ids:
            return
        entry.setdefault("added_at", now_iso())
        self.songs.append(entry)
        self._ids.add(entry["id"])

    # ------------------------------------------------------------------ sync
    def sync_with_drive(self) -> tuple[int, int]:
        """Đồng bộ catalog với file thực tế trong folder Drive.

        - Xóa khỏi catalog các bài mà file trên Drive đã bị xóa.
        - Thêm vào catalog các file mp3 bạn tự kéo thả lên Drive bằng tay.

        Trả về (số bài thêm, số bài xóa).
        """
        drive_files = {f["id"]: f for f in self.drive.list_audio_files()}

        before = len(self.songs)
        self.songs = [s for s in self.songs if s.get("drive_file_id") in drive_files]
        removed = before - len(self.songs)
        self._ids = {s["id"] for s in self.songs}

        known_file_ids = {s.get("drive_file_id") for s in self.songs}
        added = 0
        for file_id, f in drive_files.items():
            if file_id in known_file_ids:
                continue
            props = f.get("appProperties") or {}
            name = f.get("name", "")
            stem = name.rsplit(".", 1)[0] if "." in name else name
            artist, title = "", stem
            if " - " in stem:
                artist, title = stem.split(" - ", 1)
            entry = {
                "id": props.get("apex_id") or f"drive:{file_id}",
                "title": title.strip(),
                "artist": artist.strip(),
                "duration": None,
                "source": props.get("source", "drive"),
                "source_url": None,
                "thumbnail_url": None,
                "drive_file_id": file_id,
                "file_name": name,
                "size": int(f["size"]) if f.get("size") else None,
                "added_at": f.get("createdTime") or now_iso(),
            }
            if entry["id"] in self._ids:
                # Cùng 1 bài nhưng upload trùng 2 lần -> giữ bản đang có trong catalog
                log.warning("Bỏ qua file trùng trên Drive: %s", name)
                continue
            self.add(entry)
            added += 1

        return added, removed
