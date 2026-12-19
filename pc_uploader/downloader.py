"""Tải audio từ YouTube / TikTok / SoundCloud và convert sang MP3 bằng yt-dlp + FFmpeg."""

from __future__ import annotations

import logging
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from mutagen.easyid3 import EasyID3
from mutagen.id3 import ID3NoHeaderError
from yt_dlp import YoutubeDL

from config import Settings

log = logging.getLogger(__name__)

SOURCE_HOSTS = {
    "youtube": ("youtube.com", "youtu.be", "music.youtube.com"),
    "tiktok": ("tiktok.com",),
    "soundcloud": ("soundcloud.com",),
}

# Tên "âm thanh gốc" của TikTok - không dùng làm tên bài
_TIKTOK_ORIGINAL_SOUND = ("original sound", "nhạc nền", "âm thanh gốc", "son original")
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def detect_source(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower()
    for source, hosts in SOURCE_HOSTS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return source
    return None


def make_song_id(extractor_key: str | None, media_id: str | None) -> str | None:
    if not extractor_key or not media_id:
        return None
    return f"{extractor_key.lower()}:{media_id}"


def safe_filename(name: str, max_len: int = 150) -> str:
    name = _INVALID_FILENAME_CHARS.sub("", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:max_len].rstrip(" .") or "untitled"


@dataclass
class TrackRef:
    """Một bài cần xử lý. Với link playlist sẽ có nhiều TrackRef."""

    url: str
    song_id: str | None = None          # biết trước được thì chống trùng trước khi tải


@dataclass
class DownloadedTrack:
    song_id: str
    path: Path
    work_dir: Path
    title: str
    artist: str
    duration: int | None
    source: str
    source_url: str
    thumbnail_url: str | None

    @property
    def drive_name(self) -> str:
        base = f"{self.artist} - {self.title}" if self.artist else self.title
        return safe_filename(base) + ".mp3"

    def cleanup(self) -> None:
        shutil.rmtree(self.work_dir, ignore_errors=True)


class _YdlLogger:
    def debug(self, msg: str) -> None:
        if not msg.startswith("[download]"):
            log.debug(msg)

    def info(self, msg: str) -> None:
        log.debug(msg)

    def warning(self, msg: str) -> None:
        log.warning(msg)

    def error(self, msg: str) -> None:
        # yt-dlp sẽ ném DownloadError với cùng nội dung, uploader.py tự log -> tránh in 2 lần
        log.debug(msg)


def _pick_title_artist(info: dict[str, Any], source: str) -> tuple[str, str]:
    track = (info.get("track") or "").strip()
    artist = (info.get("artist") or info.get("creator") or "").strip()
    title = (info.get("title") or "").strip()
    uploader = (info.get("uploader") or info.get("channel") or "").strip()

    if source == "tiktok":
        if track and not track.lower().startswith(_TIKTOK_ORIGINAL_SOUND):
            return track, artist or uploader
        # Caption TikTok thường dài và đầy hashtag -> làm gọn lại
        title = re.sub(r"#\S+", "", title)
        title = re.sub(r"\s+", " ", title).strip() or f"TikTok {info.get('id')}"
        return title[:100], uploader

    if track:
        return track, artist or uploader
    return title or str(info.get("id")), artist or uploader


class Downloader:
    def __init__(self, settings: Settings):
        self.settings = settings
        settings.tmp_dir.mkdir(parents=True, exist_ok=True)

    def _base_opts(self) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": False,
            "noprogress": True,
            "noplaylist": True,  # link watch?v=...&list=... chỉ lấy 1 bài
            "retries": 5,
            "fragment_retries": 5,
            "socket_timeout": 30,
            "logger": _YdlLogger(),
        }
        if self.settings.ffmpeg_location:
            opts["ffmpeg_location"] = self.settings.ffmpeg_location
        if self.settings.cookies_file:
            opts["cookiefile"] = str(self.settings.cookies_file)
        if self.settings.cookies_from_browser:
            opts["cookiesfrombrowser"] = (self.settings.cookies_from_browser,)
        return opts

    # ------------------------------------------------------------ expanding
    def expand(self, url: str) -> list[TrackRef]:
        """Link đơn -> 1 TrackRef. Link playlist/album/set -> nhiều TrackRef."""
        opts = self._base_opts() | {"extract_flat": "in_playlist"}
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)

        if info.get("_type") == "playlist" or "entries" in info:
            refs = []
            for entry in info.get("entries") or []:
                if not entry:
                    continue
                entry_url = entry.get("url") or entry.get("webpage_url")
                if not entry_url:
                    continue
                refs.append(TrackRef(
                    url=entry_url,
                    song_id=make_song_id(entry.get("ie_key"), entry.get("id")),
                ))
            log.info("Playlist '%s': %d bài", info.get("title"), len(refs))
            return refs

        return [TrackRef(
            url=info.get("webpage_url") or url,
            song_id=make_song_id(info.get("extractor_key"), info.get("id")),
        )]

    # ---------------------------------------------------------- downloading
    def download(self, ref: TrackRef) -> DownloadedTrack:
        work_dir = self.settings.tmp_dir / uuid.uuid4().hex
        work_dir.mkdir(parents=True)

        opts = self._base_opts() | {
            "format": "bestaudio/best",
            "final_ext": "mp3",
            "outtmpl": str(work_dir / "%(id)s.%(ext)s"),
            "writethumbnail": True,
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": self.settings.audio_quality,
                },
                {"key": "FFmpegMetadata", "add_metadata": True},
                {"key": "EmbedThumbnail"},  # gắn ảnh bìa vào file mp3
            ],
        }

        try:
            # Luôn extract + download trong cùng 1 phiên YoutubeDL: URL stream của
            # YouTube gắn với phiên đã giải JS challenge, dùng lại ở phiên khác sẽ bị 403.
            with YoutubeDL(opts) as ydl:
                info = ydl.extract_info(ref.url, download=True)

            mp3_path = self._find_mp3(info, work_dir)
            source = (info.get("extractor_key") or "").lower() or detect_source(ref.url) or "other"
            title, artist = _pick_title_artist(info, source)
            self._write_tags(mp3_path, title, artist)

            duration = info.get("duration")
            return DownloadedTrack(
                song_id=make_song_id(info.get("extractor_key"), info.get("id"))
                or f"url:{ref.url}",
                path=mp3_path,
                work_dir=work_dir,
                title=title,
                artist=artist,
                duration=int(duration) if duration else None,
                source=source,
                source_url=info.get("webpage_url") or ref.url,
                thumbnail_url=info.get("thumbnail"),
            )
        except Exception:
            shutil.rmtree(work_dir, ignore_errors=True)
            raise

    @staticmethod
    def _find_mp3(info: dict[str, Any], work_dir: Path) -> Path:
        for d in info.get("requested_downloads") or []:
            fp = d.get("filepath")
            if fp and fp.lower().endswith(".mp3") and Path(fp).exists():
                return Path(fp)
        found = sorted(work_dir.glob("*.mp3"))
        if not found:
            raise RuntimeError("Convert xong nhưng không thấy file .mp3 (kiểm tra ffmpeg)")
        return found[0]

    @staticmethod
    def _write_tags(path: Path, title: str, artist: str) -> None:
        """Ghi đè title/artist đã làm sạch (giữ nguyên ảnh bìa đã nhúng)."""
        try:
            tags = EasyID3(str(path))
        except ID3NoHeaderError:
            tags = EasyID3()
        tags["title"] = title
        if artist:
            tags["artist"] = artist
        tags.save(str(path))
