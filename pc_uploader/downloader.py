"""Tải audio từ YouTube / TikTok / SoundCloud và convert sang MP3 bằng yt-dlp + FFmpeg."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests
from mutagen.easyid3 import EasyID3
from mutagen.id3 import APIC, ID3, ID3NoHeaderError, TALB, TIT2, TPE1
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
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_TIMESTAMP_RE = re.compile(r"(?<!\d)(\d{1,2}:\d{2}(?::\d{2})?)(?!\d)")
_LEADING_INDEX_RE = re.compile(r"^\s*(?:#?\d{1,3}[\.\)\-:]|\(\d{1,3}\)|\[\d{1,3}\])\s*")
_EDGE_JUNK_RE = re.compile(
    r"^[\s\-–—|•·:,\[\]\(\)/\\►▶➤➜➔🎵🎶🎧🔥✨⭐★☆♦]+|[\s\-–—|•·:,\[\]\(\)/\\►▶➤➜➔🎵🎶🎧🔥✨⭐★☆♦]+$"
)
_YT_VID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YT_INITIAL_DATA_RE = re.compile(
    r"(?:var\s+ytInitialData|window\[\"ytInitialData\"\])\s*=\s*(\{.+?\})\s*;\s*(?:</script>|var\s)",
    re.DOTALL,
)

MIN_CHAPTER_SECONDS = 3.0


def detect_source(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower()
    for source, hosts in SOURCE_HOSTS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return source
    return None


def extract_youtube_video_id(url: str) -> str | None:
    """Trích xuất video ID 11 ký tự nếu URL trỏ tới 1 video YouTube (kể cả kèm &list=RD...)."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if host == "youtu.be" or host.endswith(".youtu.be"):
        seg = parsed.path.strip("/").split("/")[0]
        return seg if _YT_VID_RE.match(seg) else None
    if any(host == h or host.endswith("." + h) for h in ("youtube.com", "music.youtube.com")):
        path = parsed.path.rstrip("/")
        if path == "/watch":
            vid = (parse_qs(parsed.query).get("v") or [""])[0]
            return vid if _YT_VID_RE.match(vid) else None
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 2 and parts[0] in ("shorts", "live", "embed", "v"):
            return parts[1] if _YT_VID_RE.match(parts[1]) else None
    return None


def make_song_id(extractor_key: str | None, media_id: str | None) -> str | None:
    if not extractor_key or not media_id:
        return None
    return f"{extractor_key.lower()}:{media_id}"


def make_chapter_song_id(base_song_id: str, index: int) -> str:
    return f"{base_song_id}:ch{index:02d}"


def safe_filename(name: str, max_len: int = 150) -> str:
    name = _INVALID_FILENAME_CHARS.sub("", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:max_len].rstrip(" .") or "untitled"


def parse_timestamp(ts: str) -> float | None:
    """Chuyển chuỗi MM:SS hoặc HH:MM:SS sang giây. Trả về None nếu không hợp lệ."""
    parts = ts.strip().split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 2:
        mm, ss = nums
        if ss >= 60 or mm < 0 or ss < 0:
            return None
        return float(mm * 60 + ss)
    if len(nums) == 3:
        hh, mm, ss = nums
        if mm >= 60 or ss >= 60 or hh < 0 or mm < 0 or ss < 0:
            return None
        return float(hh * 3600 + mm * 60 + ss)
    return None


def clean_chapter_title(raw: str, fallback_index: int) -> str:
    """Làm sạch tên phân cảnh (bỏ số thứ tự đầu dòng và ký tự ngăn cách thừa)."""
    text = re.sub(r"\s+", " ", raw).strip()
    # Bỏ ký tự ngăn cách ở hai đầu, lặp 2 lượt để xử lý dạng "🎵 1. - Tên bài"
    for _ in range(2):
        text = _EDGE_JUNK_RE.sub("", text).strip()
        text = _LEADING_INDEX_RE.sub("", text).strip()
        text = _EDGE_JUNK_RE.sub("", text).strip()
    return text or f"Track {fallback_index:02d}"


def _finalize_chapter_tuples(
    candidates: list[tuple[float, str]],
    total_duration: float | None = None,
) -> list[tuple[float, float | None, str]]:
    """Từ danh sách (start_sec, raw_title) chọn dãy tăng dần dài nhất và tính end_sec."""
    filtered: list[tuple[float, str]] = []
    for start_sec, raw_title in candidates:
        if start_sec < 0:
            continue
        if total_duration is not None and start_sec >= max(0.0, total_duration - MIN_CHAPTER_SECONDS):
            continue
        filtered.append((start_sec, raw_title))

    if len(filtered) < 2:
        return []

    best_run: list[tuple[float, str]] = []
    current_run: list[tuple[float, str]] = []
    for item in filtered:
        if not current_run or item[0] > current_run[-1][0]:
            current_run.append(item)
        else:
            if len(current_run) > len(best_run):
                best_run = current_run
            current_run = [item]
    if len(current_run) > len(best_run):
        best_run = current_run

    if len(best_run) < 2:
        return []

    result: list[tuple[float, float | None, str]] = []
    for idx, (start_sec, raw_title) in enumerate(best_run):
        if idx + 1 < len(best_run):
            end_sec: float | None = best_run[idx + 1][0]
        elif total_duration is not None and total_duration > start_sec:
            end_sec = float(total_duration)
        else:
            end_sec = None

        if end_sec is not None and (end_sec - start_sec) < MIN_CHAPTER_SECONDS:
            continue

        title = clean_chapter_title(raw_title, len(result) + 1)
        result.append((start_sec, end_sec, title))

    return result if len(result) >= 2 else []


def parse_description_chapters(
    description: str,
    total_duration: float | None = None,
) -> list[tuple[float, float | None, str]]:
    """Tự động parse tracklist có timestamp từ phần mô tả hoặc bình luận ghim.

    Hỗ trợ các kiểu phổ biến:
        0:00 Thương Nhau Đến Thế
        03:28 - Trả Cho Anh
        1. [09:18] Mashup Tình Ta 2 Ngã
        00:00 - 03:28 Thương Nhau Đến Thế
        Thương Nhau Đến Thế 03:28
    """
    if not description:
        return []

    raw_candidates: list[tuple[float, str]] = []
    for line in description.splitlines():
        cleaned_line = _URL_RE.sub(" ", line).strip()
        if not cleaned_line:
            continue
        matches = list(_TIMESTAMP_RE.finditer(cleaned_line))
        if not matches:
            continue
        start_sec = parse_timestamp(matches[0].group(1))
        if start_sec is None:
            continue

        # Xóa tất cả timestamp trên dòng (hỗ trợ cả dạng range "0:00 - 3:28 Tên bài")
        title_part = _TIMESTAMP_RE.sub(" ", cleaned_line)
        raw_candidates.append((start_sec, title_part))

    return _finalize_chapter_tuples(raw_candidates, total_duration)


def _yt_text(node: Any) -> str:
    """Lấy text từ cấu trúc Text của YouTube InnerTube (simpleText / runs / content)."""
    if isinstance(node, str):
        return node.strip()
    if not isinstance(node, dict):
        return ""
    if isinstance(node.get("simpleText"), str):
        return node["simpleText"].strip()
    if isinstance(node.get("content"), str):
        return node["content"].strip()
    runs = node.get("runs")
    if isinstance(runs, list):
        return "".join(str(r.get("text") or "") for r in runs if isinstance(r, dict)).strip()
    return ""


def extract_chapters_from_yt_initial_data(
    data: Any,
    total_duration: float | None = None,
) -> list[tuple[float, float | None, str]]:
    """Quét trực tiếp ytInitialData để bắt mọi kiểu Phân cảnh YouTube (thủ công, AI auto-chapters, ViewModel)."""
    if not isinstance(data, dict):
        return []

    player_bar_items: list[tuple[float, str]] = []
    panel_lists: list[list[tuple[float, str]]] = []
    entity_lists: list[list[tuple[float, str]]] = []
    descriptions: list[str] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            if "chapterRenderer" in obj and isinstance(obj["chapterRenderer"], dict):
                cr = obj["chapterRenderer"]
                ms = cr.get("timeRangeStartMillis")
                title = _yt_text(cr.get("title"))
                if ms is not None and title:
                    try:
                        player_bar_items.append((float(ms) / 1000.0, title))
                    except (TypeError, ValueError):
                        pass

            if "macroMarkersListRenderer" in obj and isinstance(obj["macroMarkersListRenderer"], dict):
                contents = obj["macroMarkersListRenderer"].get("contents")
                if isinstance(contents, list):
                    items: list[tuple[float, str]] = []
                    for entry in contents:
                        if not isinstance(entry, dict):
                            continue
                        item = entry.get("macroMarkersListItemRenderer")
                        if not isinstance(item, dict):
                            continue
                        title = _yt_text(item.get("title"))
                        ts_text = _yt_text(item.get("timeDescription"))
                        sec = parse_timestamp(ts_text) if ts_text else None
                        if sec is None:
                            raw_sec = (
                                ((item.get("onTap") or {}).get("watchEndpoint") or {}).get("startTimeSeconds")
                            )
                            if raw_sec is not None:
                                try:
                                    sec = float(raw_sec)
                                except (TypeError, ValueError):
                                    sec = None
                        if sec is not None and title:
                            items.append((sec, title))
                    if len(items) >= 2:
                        panel_lists.append(items)

            if "macroMarkersListEntity" in obj and isinstance(obj["macroMarkersListEntity"], dict):
                ml = obj["macroMarkersListEntity"].get("markersList")
                if isinstance(ml, dict) and ml.get("markerType") != "MARKER_TYPE_HEATMAP":
                    markers = ml.get("markers")
                    if isinstance(markers, list):
                        e_items: list[tuple[float, str]] = []
                        for mk in markers:
                            if not isinstance(mk, dict):
                                continue
                            title = _yt_text(mk.get("title"))
                            ms = mk.get("startMillis")
                            if title and ms is not None:
                                try:
                                    e_items.append((float(ms) / 1000.0, title))
                                except (TypeError, ValueError):
                                    pass
                        if len(e_items) >= 2:
                            entity_lists.append(e_items)

            attr_desc = obj.get("attributedDescriptionBodyText") or obj.get("attributedDescription")
            if isinstance(attr_desc, dict) and isinstance(attr_desc.get("content"), str):
                descriptions.append(attr_desc["content"])

            for v in obj.values():
                if isinstance(v, (dict, list)):
                    _walk(v)
        elif isinstance(obj, list):
            for el in obj:
                if isinstance(el, (dict, list)):
                    _walk(el)

    _walk(data)

    if len(player_bar_items) >= 2:
        res = _finalize_chapter_tuples(player_bar_items, total_duration)
        if len(res) >= 2:
            return res

    for p_items in panel_lists:
        res = _finalize_chapter_tuples(p_items, total_duration)
        if len(res) >= 2:
            return res

    for e_items in entity_lists:
        res = _finalize_chapter_tuples(e_items, total_duration)
        if len(res) >= 2:
            return res

    for desc in descriptions:
        res = parse_description_chapters(desc, total_duration)
        if len(res) >= 2:
            return res

    return []


def _fetch_youtube_watch_chapters_fallback(
    video_id: str,
    total_duration: float | None = None,
) -> list[tuple[float, float | None, str]]:
    """Tải nhanh HTML trang watch của YouTube để trích xuất Phân cảnh từ ytInitialData khi yt-dlp bỏ sót."""
    try:
        resp = requests.get(
            f"https://www.youtube.com/watch?v={video_id}&hl=vi",
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
            },
            cookies={"CONSENT": "YES+cb.20210328-17-p0.en+FX+999"},
            timeout=12,
        )
        if resp.status_code != 200 or not resp.text:
            return []
        m = _YT_INITIAL_DATA_RE.search(resp.text)
        if not m:
            return []
        data = json.loads(m.group(1))
        return extract_chapters_from_yt_initial_data(data, total_duration)
    except Exception as exc:  # noqa: BLE001
        log.debug("Fallback ytInitialData cho %s không lấy được: %s", video_id, exc)
        return []


@dataclass
class ChapterInfo:
    """Một phân cảnh (bài hát con) bên trong video dài / remix compilation."""

    index: int
    title: str
    artist: str
    start_time: float
    end_time: float | None
    song_id: str

    @property
    def duration(self) -> int | None:
        if self.end_time is None:
            return None
        diff = int(round(self.end_time - self.start_time))
        return diff if diff > 0 else None


@dataclass
class InspectResult:
    """Metadata chi tiết của một link cùng danh sách phân cảnh (nếu phát hiện)."""

    url: str
    source: str
    is_playlist: bool
    song_id: str | None
    title: str
    artist: str
    duration: int | None
    thumbnail_url: str | None
    chapters: list[ChapterInfo]
    chapter_source: str = "none"  # "chapters" | "description" | "comment" | "none"


def _tuples_to_chapter_infos(
    rows: list[tuple[float, float | None, str]],
    base_song_id: str,
    default_artist: str,
) -> list[ChapterInfo]:
    return [
        ChapterInfo(
            index=idx,
            title=title,
            artist=default_artist,
            start_time=start_f,
            end_time=end_f,
            song_id=make_chapter_song_id(base_song_id, idx),
        )
        for idx, (start_f, end_f, title) in enumerate(rows, 1)
    ]


def extract_chapters_from_info(
    info: dict[str, Any],
    base_song_id: str,
    default_artist: str,
) -> tuple[list[ChapterInfo], str]:
    """Trích danh sách phân cảnh từ metadata yt-dlp (ưu tiên YouTube Chapters, fallback mô tả & bình luận)."""
    total_duration_raw = info.get("duration")
    total_duration = float(total_duration_raw) if total_duration_raw else None

    raw_chapters = info.get("chapters") or []
    parsed_official: list[ChapterInfo] = []
    for ch in raw_chapters:
        if not isinstance(ch, dict):
            continue
        start = ch.get("start_time")
        end = ch.get("end_time")
        if start is None:
            continue
        start_f = float(start)
        end_f = float(end) if end is not None else total_duration
        if end_f is not None and (end_f - start_f) < MIN_CHAPTER_SECONDS:
            continue
        idx = len(parsed_official) + 1
        title = clean_chapter_title(str(ch.get("title") or ""), idx)
        parsed_official.append(
            ChapterInfo(
                index=idx,
                title=title,
                artist=default_artist,
                start_time=start_f,
                end_time=end_f,
                song_id=make_chapter_song_id(base_song_id, idx),
            )
        )
    if len(parsed_official) >= 2:
        return parsed_official, "chapters"

    desc_rows = parse_description_chapters(str(info.get("description") or ""), total_duration)
    if len(desc_rows) >= 2:
        return _tuples_to_chapter_infos(desc_rows, base_song_id, default_artist), "description"

    comments = info.get("comments") or []
    if isinstance(comments, list) and comments:
        # Ưu tiên bình luận được ghim / thả tim bởi chủ kênh trước
        sorted_comments = sorted(
            (c for c in comments if isinstance(c, dict)),
            key=lambda c: (
                not bool(c.get("is_pinned")),
                not bool(c.get("is_favorited")),
                -(int(c.get("like_count") or 0)),
            ),
        )
        for c in sorted_comments:
            c_rows = parse_description_chapters(str(c.get("text") or ""), total_duration)
            if len(c_rows) >= 2:
                return _tuples_to_chapter_infos(c_rows, base_song_id, default_artist), "comment"

    return [], "none"


def resolve_ffmpeg_bin(settings: Settings) -> str:
    """Tìm đường dẫn file thực thi ffmpeg từ settings hoặc PATH."""
    if settings.ffmpeg_location:
        loc = Path(settings.ffmpeg_location)
        if loc.is_file():
            return str(loc)
        for name in ("ffmpeg.exe", "ffmpeg"):
            cand = loc / name
            if cand.is_file():
                return str(cand)
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise RuntimeError("Không tìm thấy ffmpeg. Kiểm tra FFMPEG_LOCATION hoặc PATH.")


def _append_timestamp_url(url: str, start_seconds: float) -> str:
    sec = int(max(0, start_seconds))
    if sec <= 0:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}t={sec}s"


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

    # ------------------------------------------------------------ inspecting
    def inspect(self, url: str) -> InspectResult:
        """Phân tích metadata và danh sách phân cảnh (Chapters / mô tả / bình luận ghim) mà không tải audio."""
        yt_vid = extract_youtube_video_id(url)
        target_url = f"https://www.youtube.com/watch?v={yt_vid}" if yt_vid else url

        opts = self._base_opts() | {
            "extract_flat": "in_playlist",
            "skip_download": True,
            "ignore_no_formats_error": True,
        }
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(target_url, download=False)

        source = (info.get("extractor_key") or "").lower() or detect_source(url) or "other"
        is_playlist = info.get("_type") == "playlist" or "entries" in info
        if is_playlist:
            return InspectResult(
                url=info.get("webpage_url") or url,
                source=source,
                is_playlist=True,
                song_id=make_song_id(info.get("extractor_key"), info.get("id")),
                title=(info.get("title") or "Playlist").strip(),
                artist=(info.get("uploader") or info.get("channel") or "").strip(),
                duration=None,
                thumbnail_url=info.get("thumbnail"),
                chapters=[],
                chapter_source="none",
            )

        title, artist = _pick_title_artist(info, source)
        media_id = info.get("id") or yt_vid
        base_song_id = make_song_id(info.get("extractor_key") or ("youtube" if yt_vid else None), media_id) or f"url:{target_url}"
        chapters, chapter_source = extract_chapters_from_info(info, base_song_id, artist)
        duration = info.get("duration")
        total_duration = float(duration) if duration else None

        # Fallback 1: Quét trực tiếp ytInitialData trên trang watch YouTube (bắt AI Auto-Chapters & ViewModel mới)
        if len(chapters) < 2 and (yt_vid or (source == "youtube" and media_id)):
            vid_to_check = yt_vid or str(media_id)
            yt_rows = _fetch_youtube_watch_chapters_fallback(vid_to_check, total_duration)
            if len(yt_rows) >= 2:
                chapters = _tuples_to_chapter_infos(yt_rows, base_song_id, artist)
                chapter_source = "chapters"

        # Fallback 2: Nhiều kênh nhạc Remix Việt Nam ghim tracklist ở bình luận đầu tiên thay vì mô tả
        if len(chapters) < 2 and (yt_vid or source == "youtube"):
            c_rows = self._fetch_youtube_comment_chapters(target_url, total_duration)
            if len(c_rows) >= 2:
                chapters = _tuples_to_chapter_infos(c_rows, base_song_id, artist)
                chapter_source = "comment"

        log.info(
            "Inspect '%s' (%s): phát hiện %d phân cảnh (nguồn: %s)",
            title,
            base_song_id,
            len(chapters),
            chapter_source,
        )

        return InspectResult(
            url=info.get("webpage_url") or target_url,
            source=source,
            is_playlist=False,
            song_id=base_song_id,
            title=title,
            artist=artist,
            duration=int(duration) if duration else None,
            thumbnail_url=info.get("thumbnail"),
            chapters=chapters,
            chapter_source=chapter_source,
        )

    def _fetch_youtube_comment_chapters(
        self,
        url: str,
        total_duration: float | None,
    ) -> list[tuple[float, float | None, str]]:
        """Đọc nhanh top 15 bình luận (ưu tiên bình luận ghim) để tìm tracklist timestamp."""
        opts = self._base_opts() | {
            "skip_download": True,
            "ignore_no_formats_error": True,
            "getcomments": True,
            "extractor_args": {
                "youtube": {
                    "max_comments": ["15", "15", "0", "0"],
                    "comment_sort": ["top"],
                }
            },
        }
        try:
            with YoutubeDL(opts) as ydl:
                c_info = ydl.extract_info(url, download=False)
            comments = c_info.get("comments") or []
            if not isinstance(comments, list):
                return []
            sorted_comments = sorted(
                (c for c in comments if isinstance(c, dict)),
                key=lambda c: (
                    not bool(c.get("is_pinned")),
                    not bool(c.get("is_favorited")),
                    -(int(c.get("like_count") or 0)),
                ),
            )
            for c in sorted_comments:
                rows = parse_description_chapters(str(c.get("text") or ""), total_duration)
                if len(rows) >= 2:
                    return rows
        except Exception as exc:  # noqa: BLE001
            log.debug("Không đọc được bình luận cho %s: %s", url, exc)
        return []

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

    def download_chapters(
        self,
        url: str,
        chapters: list[ChapterInfo],
        on_progress: Callable[[str, str], None] | None = None,
        on_track: Callable[[DownloadedTrack, int, int], None] | None = None,
    ) -> list[DownloadedTrack]:
        """Tải audio gốc 1 lần duy nhất rồi dùng FFmpeg tách từng phân cảnh thành file MP3 riêng.

        Nếu truyền `on_track`, callback được gọi ngay sau khi từng bài được cắt xong và
        thư mục tạm sẽ được tự động dọn dẹp khi hàm kết thúc.
        Nếu không truyền `on_track`, trả về danh sách `DownloadedTrack` (người gọi tự dọn `work_dir`).
        """
        if not chapters:
            return []

        yt_vid = extract_youtube_video_id(url)
        target_url = f"https://www.youtube.com/watch?v={yt_vid}" if yt_vid else url

        ffmpeg_bin = resolve_ffmpeg_bin(self.settings)
        work_dir = self.settings.tmp_dir / uuid.uuid4().hex
        work_dir.mkdir(parents=True)

        opts = self._base_opts() | {
            "format": "bestaudio/best",
            "outtmpl": str(work_dir / "source.%(ext)s"),
            "writethumbnail": True,
        }

        try:
            if on_progress:
                on_progress("downloading", "Đang tải audio gốc từ nguồn để tách bài...")

            with YoutubeDL(opts) as ydl:
                info = ydl.extract_info(target_url, download=True)

            source_audio = self._find_source_audio(info, work_dir)
            cover_bytes, cover_mime = self._prepare_cover_art(work_dir, ffmpeg_bin)

            source = (info.get("extractor_key") or "").lower() or detect_source(url) or "other"
            video_title, default_artist = _pick_title_artist(info, source)
            base_song_id = make_song_id(info.get("extractor_key"), info.get("id")) or f"url:{url}"
            webpage_url = info.get("webpage_url") or url
            thumbnail_url = info.get("thumbnail")
            total_duration = float(info["duration"]) if info.get("duration") else None

            tracks: list[DownloadedTrack] = []
            total = len(chapters)

            for pos, ch in enumerate(chapters, 1):
                title = ch.title.strip() or f"Track {ch.index:02d}"
                artist = (ch.artist or "").strip() or default_artist
                song_id = ch.song_id or make_chapter_song_id(base_song_id, ch.index)

                if on_progress:
                    on_progress(
                        "splitting",
                        f"[{pos}/{total}] Đang tách & convert MP3 ({self.settings.audio_quality}kbps): {title}",
                    )

                out_mp3 = work_dir / f"chapter_{ch.index:03d}.mp3"
                self.split_audio_segment(
                    ffmpeg_bin=ffmpeg_bin,
                    source_audio=source_audio,
                    out_mp3=out_mp3,
                    start_time=ch.start_time,
                    end_time=ch.end_time,
                    audio_quality=self.settings.audio_quality,
                )
                self._write_tags_with_cover(
                    out_mp3,
                    title=title,
                    artist=artist,
                    album=video_title,
                    cover_bytes=cover_bytes,
                    cover_mime=cover_mime,
                )

                end_for_dur = ch.end_time if ch.end_time is not None else total_duration
                duration: int | None = None
                if end_for_dur is not None and end_for_dur > ch.start_time:
                    duration = int(round(end_for_dur - ch.start_time))

                track = DownloadedTrack(
                    song_id=song_id,
                    path=out_mp3,
                    work_dir=work_dir,
                    title=title,
                    artist=artist,
                    duration=duration,
                    source=source,
                    source_url=_append_timestamp_url(webpage_url, ch.start_time),
                    thumbnail_url=thumbnail_url,
                )
                tracks.append(track)

                if on_track is not None:
                    try:
                        on_track(track, pos, total)
                    finally:
                        out_mp3.unlink(missing_ok=True)

            return tracks
        except Exception:
            shutil.rmtree(work_dir, ignore_errors=True)
            raise
        finally:
            if on_track is not None:
                shutil.rmtree(work_dir, ignore_errors=True)

    @staticmethod
    def split_audio_segment(
        ffmpeg_bin: str,
        source_audio: Path,
        out_mp3: Path,
        start_time: float,
        end_time: float | None,
        audio_quality: str = "320",
    ) -> Path:
        """Cắt một đoạn [start_time, end_time] từ file audio gốc sang MP3 bằng FFmpeg."""
        cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
        if start_time > 0:
            cmd += ["-ss", f"{start_time:.3f}"]
        cmd += ["-i", str(source_audio)]
        if end_time is not None and end_time > start_time:
            cmd += ["-t", f"{end_time - start_time:.3f}"]
        cmd += [
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            f"{audio_quality}k",
            str(out_mp3),
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode != 0 or not out_mp3.exists() or out_mp3.stat().st_size == 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"FFmpeg cắt bài thất bại: {err or 'unknown error'}")
        return out_mp3

    @staticmethod
    def _find_source_audio(info: dict[str, Any], work_dir: Path) -> Path:
        thumb_exts = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
        for d in info.get("requested_downloads") or []:
            fp = d.get("filepath")
            if fp:
                p = Path(fp)
                if p.exists() and p.suffix.lower() not in thumb_exts:
                    return p
        for p in sorted(work_dir.glob("source.*")):
            if p.is_file() and p.suffix.lower() not in thumb_exts and not p.name.endswith(".part"):
                return p
        raise RuntimeError("Tải xong nhưng không tìm thấy file audio nguồn để tách bài.")

    @staticmethod
    def _prepare_cover_art(work_dir: Path, ffmpeg_bin: str) -> tuple[bytes | None, str]:
        """Tìm ảnh thumbnail đã tải và chuẩn hóa sang JPEG để nhúng vào ID3 APIC."""
        thumb_exts = (".jpg", ".jpeg", ".png", ".webp")
        thumb_file: Path | None = None
        for p in sorted(work_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in thumb_exts:
                thumb_file = p
                break
        if thumb_file is None:
            return None, "image/jpeg"

        ext = thumb_file.suffix.lower()
        if ext in (".jpg", ".jpeg"):
            return thumb_file.read_bytes(), "image/jpeg"
        if ext == ".png":
            return thumb_file.read_bytes(), "image/png"

        # Convert .webp -> .jpg bằng ffmpeg để tương thích tối đa mọi trình phát nhạc
        jpg_path = work_dir / "cover.jpg"
        proc = subprocess.run(
            [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(thumb_file), str(jpg_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0 and jpg_path.exists() and jpg_path.stat().st_size > 0:
            return jpg_path.read_bytes(), "image/jpeg"
        return None, "image/jpeg"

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

    @staticmethod
    def _write_tags_with_cover(
        path: Path,
        title: str,
        artist: str,
        album: str | None = None,
        cover_bytes: bytes | None = None,
        cover_mime: str = "image/jpeg",
    ) -> None:
        """Ghi thẻ ID3v2.3 (title, artist, album, ảnh bìa) cho file MP3 đã cắt."""
        try:
            tags = ID3(str(path))
        except ID3NoHeaderError:
            tags = ID3()
        tags.delall("TIT2")
        tags.add(TIT2(encoding=3, text=title))
        tags.delall("TPE1")
        if artist:
            tags.add(TPE1(encoding=3, text=artist))
        if album:
            tags.delall("TALB")
            tags.add(TALB(encoding=3, text=album))
        if cover_bytes:
            tags.delall("APIC")
            tags.add(
                APIC(
                    encoding=3,
                    mime=cover_mime,
                    type=3,
                    desc="Cover",
                    data=cover_bytes,
                )
            )
        tags.save(str(path), v2_version=3)
