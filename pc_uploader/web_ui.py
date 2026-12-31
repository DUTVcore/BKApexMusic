"""BKApexMusic PC Web UI (FastAPI).

Chạy giao diện web local để:
- Nghe nhạc trực tiếp (stream từ Google Drive hỗ trợ Range / tua nhạc)
- Dán link YouTube / TikTok / SoundCloud để tải MP3 & upload lên Drive
- Tìm kiếm, đồng bộ (sync) và quản lý kho nhạc catalog.json

Cách chạy:
    venv\\Scripts\\python.exe web_ui.py
"""

from __future__ import annotations

import argparse
import logging
import socket
import sys
import threading
import uuid
import webbrowser
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import requests
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

# Đảm bảo import được các module cùng thư mục dù chạy từ thư mục cha
UPLOADER_DIR = Path(__file__).resolve().parent
if str(UPLOADER_DIR) not in sys.path:
    sys.path.insert(0, str(UPLOADER_DIR))

from catalog import Catalog, now_iso  # noqa: E402
from config import check_ffmpeg, load_settings  # noqa: E402
from downloader import (  # noqa: E402
    ChapterInfo,
    DownloadedTrack,
    Downloader,
    detect_source,
    make_chapter_song_id,
    parse_description_chapters,
)
from drive_client import DriveClient, get_credentials  # noqa: E402

APP_VERSION = "1.2.1"

log = logging.getLogger("web_ui")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

STATIC_DIR = UPLOADER_DIR / "static"
app = FastAPI(title="BKApexMusic PC UI")

# Trạng thái dùng chung (được bảo vệ bởi lock)
_state_lock = threading.RLock()
_settings = None
_drive: DriveClient | None = None
_catalog: Catalog | None = None
_folder_name: str = ""
_downloader: Downloader | None = None


@dataclass
class UploadJob:
    id: str
    url: str
    status: str = "queued"  # queued | expanding | downloading | splitting | uploading | done | skipped | error
    message: str = "Đang chờ xử lý..."
    title: str = ""
    artist: str = ""
    created_at: str = field(default_factory=now_iso)


_jobs: list[UploadJob] = []
_jobs_lock = threading.Lock()


def _ensure_initialized() -> tuple[Any, DriveClient, Catalog]:
    global _settings, _drive, _catalog, _folder_name, _downloader
    with _state_lock:
        if _settings is None:
            _settings = load_settings()
        if _drive is None:
            _drive = DriveClient(_settings, interactive=False)
            _folder_name = _drive.check_folder()
        if _catalog is None:
            _catalog = Catalog(_drive, _settings.catalog_cache_path).load()
        if _downloader is None:
            _downloader = Downloader(_settings)
        return _settings, _drive, _catalog


def _update_job(job: UploadJob, **kwargs: Any) -> None:
    with _jobs_lock:
        for k, v in kwargs.items():
            setattr(job, k, v)


def _process_upload_job(job: UploadJob) -> None:
    try:
        settings, drive, catalog = _ensure_initialized()
        check_ffmpeg(settings)
        assert _downloader is not None

        if detect_source(job.url) is None:
            _update_job(
                job,
                status="error",
                message="Chỉ hỗ trợ link YouTube, TikTok hoặc SoundCloud.",
            )
            return

        _update_job(job, status="expanding", message="Đang phân tích link...")
        refs = _downloader.expand(job.url)
        if not refs:
            _update_job(job, status="error", message="Không tìm thấy bài hát nào từ link này.")
            return

        added_count = 0
        skipped_count = 0
        last_title = ""
        last_artist = ""

        for idx, ref in enumerate(refs, 1):
            prefix = f"[{idx}/{len(refs)}] " if len(refs) > 1 else ""
            with _state_lock:
                if ref.song_id and catalog.has(ref.song_id):
                    skipped_count += 1
                    continue

            _update_job(
                job,
                status="downloading",
                message=f"{prefix}Đang tải & convert sang MP3 ({settings.audio_quality}kbps)...",
            )
            track = _downloader.download(ref)
            try:
                last_title = track.title
                last_artist = track.artist
                with _state_lock:
                    if catalog.has(track.song_id):
                        skipped_count += 1
                        continue

                _update_job(
                    job,
                    status="uploading",
                    title=track.title,
                    artist=track.artist,
                    message=f"{prefix}Đang upload '{track.drive_name}' lên Google Drive...",
                )
                with _state_lock:
                    uploaded = drive.upload_audio(
                        track.path,
                        track.drive_name,
                        app_properties={
                            "apex_id": track.song_id,
                            "source": track.source,
                        },
                    )
                    catalog.add(
                        {
                            "id": track.song_id,
                            "title": track.title,
                            "artist": track.artist,
                            "duration": track.duration,
                            "source": track.source,
                            "source_url": track.source_url,
                            "thumbnail_url": track.thumbnail_url,
                            "drive_file_id": uploaded["id"],
                            "file_name": uploaded.get("name", track.drive_name),
                            "size": int(uploaded["size"])
                            if uploaded.get("size")
                            else track.path.stat().st_size,
                        }
                    )
                    catalog.save()
                    added_count += 1
            finally:
                track.cleanup()

        if added_count > 0:
            msg = (
                f"Hoàn tất! Đã thêm {added_count} bài"
                + (f" (bỏ qua {skipped_count} bài trùng)" if skipped_count else "")
            )
            _update_job(
                job,
                status="done",
                title=last_title,
                artist=last_artist,
                message=msg,
            )
        else:
            _update_job(
                job,
                status="skipped",
                title=last_title,
                artist=last_artist,
                message="Bài hát này đã có sẵn trong kho nhạc rồi.",
            )
    except Exception as exc:
        log.exception("Upload job failed for %s", job.url)
        _update_job(job, status="error", message=str(exc))


def _process_chapter_upload_job(
    job: UploadJob,
    chapters: list[ChapterInfo],
    playlist_name: str | None = None,
) -> None:
    try:
        settings, drive, catalog = _ensure_initialized()
        check_ffmpeg(settings)
        assert _downloader is not None

        if detect_source(job.url) is None:
            _update_job(
                job,
                status="error",
                message="Chỉ hỗ trợ link YouTube, TikTok hoặc SoundCloud.",
            )
            return

        pending: list[ChapterInfo] = []
        existing_song_ids: list[str] = []
        skipped_count = 0
        with _state_lock:
            for ch in chapters:
                if ch.song_id and catalog.has(ch.song_id):
                    skipped_count += 1
                    existing_song_ids.append(ch.song_id)
                else:
                    pending.append(ch)

        clean_playlist = (playlist_name or "").strip() or None
        playlist_id: str | None = None
        if clean_playlist and existing_song_ids:
            with _state_lock:
                pl = catalog.find_or_create_playlist(clean_playlist)
                playlist_id = pl["id"]
                for sid in existing_song_ids:
                    catalog.set_playlist_song(playlist_id, sid, True)
                catalog.save()

        if not pending:
            msg = "Tất cả các bài đã chọn đều đã có sẵn trong kho nhạc."
            if clean_playlist:
                msg += f" Đã cập nhật playlist '{clean_playlist}'."
            _update_job(job, status="skipped", message=msg)
            return

        added_count = 0
        last_title = ""
        last_artist = ""

        def _on_progress(stage: str, msg: str) -> None:
            _update_job(job, status=stage, message=msg)

        def _on_track(track: DownloadedTrack, pos: int, total: int) -> None:
            nonlocal added_count, skipped_count, last_title, last_artist, playlist_id
            last_title = track.title
            last_artist = track.artist
            with _state_lock:
                if catalog.has(track.song_id):
                    skipped_count += 1
                    if clean_playlist:
                        if playlist_id is None:
                            playlist_id = catalog.find_or_create_playlist(clean_playlist)["id"]
                        catalog.set_playlist_song(playlist_id, track.song_id, True)
                        catalog.save()
                    return

            _update_job(
                job,
                status="uploading",
                title=track.title,
                artist=track.artist,
                message=f"[{pos}/{total}] Đang upload '{track.drive_name}' lên Google Drive...",
            )
            with _state_lock:
                uploaded = drive.upload_audio(
                    track.path,
                    track.drive_name,
                    app_properties={
                        "apex_id": track.song_id,
                        "source": track.source,
                    },
                )
                catalog.add(
                    {
                        "id": track.song_id,
                        "title": track.title,
                        "artist": track.artist,
                        "duration": track.duration,
                        "source": track.source,
                        "source_url": track.source_url,
                        "thumbnail_url": track.thumbnail_url,
                        "drive_file_id": uploaded["id"],
                        "file_name": uploaded.get("name", track.drive_name),
                        "size": int(uploaded["size"])
                        if uploaded.get("size")
                        else track.path.stat().st_size,
                    }
                )
                if clean_playlist:
                    if playlist_id is None:
                        playlist_id = catalog.find_or_create_playlist(clean_playlist)["id"]
                    catalog.set_playlist_song(playlist_id, track.song_id, True)
                catalog.save()
                added_count += 1

        _downloader.download_chapters(
            job.url,
            pending,
            on_progress=_on_progress,
            on_track=_on_track,
        )

        if added_count > 0:
            msg = (
                f"Tách bài hoàn tất! Đã thêm {added_count} bài"
                + (f" (bỏ qua {skipped_count} bài trùng)" if skipped_count else "")
                + (f" vào playlist '{clean_playlist}'" if clean_playlist else "")
            )
            _update_job(
                job,
                status="done",
                title=last_title,
                artist=last_artist,
                message=msg,
            )
        else:
            _update_job(
                job,
                status="skipped",
                title=last_title,
                artist=last_artist,
                message="Các bài đã chọn đều đã có sẵn trong kho nhạc.",
            )
    except Exception as exc:
        log.exception("Chapter upload job failed for %s", job.url)
        _update_job(job, status="error", message=str(exc))


# ------------------------------------------------------------------ models
class UploadRequest(BaseModel):
    urls: str


class InspectRequest(BaseModel):
    url: str


class ChapterSelection(BaseModel):
    index: int
    title: str
    artist: str = ""
    start_time: float
    end_time: float | None = None
    song_id: str = ""


class ChapterUploadRequest(BaseModel):
    url: str
    chapters: list[ChapterSelection]
    playlist_name: str | None = None


class TracklistParseRequest(BaseModel):
    text: str
    duration: float | None = None
    base_song_id: str = ""
    artist: str = ""


class SongMetadataUpdate(BaseModel):
    title: str | None = None
    artist: str | None = None
    thumbnail_url: str | None = None


class PlaylistCreateRequest(BaseModel):
    name: str


class PlaylistSongRequest(BaseModel):
    song_id: str
    present: bool = True


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


_server_port: int = 8787

_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


# ------------------------------------------------------------------ routes
@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers=_NO_CACHE_HEADERS)


@app.get("/manifest.json")
def pwa_manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
def pwa_sw() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers=_NO_CACHE_HEADERS,
    )


@app.get("/icon.svg")
def pwa_icon() -> FileResponse:
    return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml")


@app.get("/logo.png")
def pwa_logo_png() -> FileResponse:
    return FileResponse(STATIC_DIR / "logo.png", media_type="image/png")


@app.get("/api/server-info")
def server_info() -> dict[str, Any]:
    lan_ip = _detect_lan_ip()
    return {
        "lan_ip": lan_ip,
        "port": _server_port,
        "lan_url": f"http://{lan_ip}:{_server_port}",
        "local_url": f"http://127.0.0.1:{_server_port}",
        "version": APP_VERSION,
    }


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "version": APP_VERSION, "features": ["chapters_v2"]}


@app.get("/api/songs")
def list_songs(refresh: bool = False) -> dict[str, Any]:
    try:
        _, _, catalog = _ensure_initialized()
        with _state_lock:
            if refresh:
                catalog.load()
            songs = list(reversed(catalog.songs))
            return {
                "folder_name": _folder_name,
                "total": len(songs),
                "songs": songs,
                "favorites": list(catalog.favorites),
                "playlists": list(catalog.playlists),
            }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/sync")
def sync_drive() -> dict[str, Any]:
    try:
        _, _, catalog = _ensure_initialized()
        with _state_lock:
            catalog.load()
            added, removed = catalog.sync_with_drive()
            catalog.save()
            songs = list(reversed(catalog.songs))
            return {
                "added": added,
                "removed": removed,
                "total": len(songs),
                "folder_name": _folder_name,
                "songs": songs,
                "favorites": list(catalog.favorites),
                "playlists": list(catalog.playlists),
            }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/upload")
def start_upload(req: UploadRequest) -> dict[str, Any]:
    raw_lines = [line.strip() for line in req.urls.splitlines() if line.strip()]
    if not raw_lines:
        raise HTTPException(status_code=400, detail="Vui lòng nhập ít nhất 1 link nhạc.")

    created: list[dict[str, Any]] = []
    for url in raw_lines:
        job = UploadJob(id=uuid.uuid4().hex[:10], url=url)
        with _jobs_lock:
            _jobs.insert(0, job)
            del _jobs[30:]
        thread = threading.Thread(target=_process_upload_job, args=(job,), daemon=True)
        thread.start()
        created.append(asdict(job))

    return {"jobs": created}


@app.post("/api/inspect")
def inspect_url(req: InspectRequest) -> dict[str, Any]:
    """Phân tích 1 link để kiểm tra xem có Phân cảnh (Chapters) / tracklist hay không."""
    url = req.url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="Vui lòng nhập link nhạc.")
    if detect_source(url) is None:
        raise HTTPException(
            status_code=400,
            detail="Chỉ hỗ trợ link YouTube, TikTok hoặc SoundCloud.",
        )

    try:
        _, _, catalog = _ensure_initialized()
        assert _downloader is not None
        info = _downloader.inspect(url)
        with _state_lock:
            already_exists = bool(info.song_id and catalog.has(info.song_id))
            chapters_payload = [
                {
                    "index": ch.index,
                    "song_id": ch.song_id,
                    "title": ch.title,
                    "artist": ch.artist,
                    "start_time": ch.start_time,
                    "end_time": ch.end_time,
                    "duration": ch.duration,
                    "already_exists": catalog.has(ch.song_id),
                }
                for ch in info.chapters
            ]
        return {
            "url": info.url,
            "source": info.source,
            "is_playlist": info.is_playlist,
            "song_id": info.song_id,
            "title": info.title,
            "artist": info.artist,
            "duration": info.duration,
            "thumbnail_url": info.thumbnail_url,
            "already_exists": already_exists,
            "has_chapters": len(chapters_payload) >= 2,
            "chapter_source": info.chapter_source,
            "chapters": chapters_payload,
        }
    except HTTPException:
        raise
    except Exception as exc:
        log.exception("Inspect failed for %s", url)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/parse-tracklist")
def parse_tracklist_api(req: TracklistParseRequest) -> dict[str, Any]:
    """Parse đoạn text chứa timestamp (0:00 Tên bài...) do người dùng tự dán vào modal."""
    rows = parse_description_chapters(req.text, req.duration)
    if len(rows) < 2:
        raise HTTPException(
            status_code=400,
            detail="Cần ít nhất 2 mốc thời gian tăng dần (ví dụ: '0:00 Bài 1' trên mỗi dòng).",
        )
    base_id = req.base_song_id.strip() or "manual"
    artist = req.artist.strip()
    try:
        _, _, catalog = _ensure_initialized()
    except Exception:
        catalog = None

    chapters_payload = []
    with _state_lock:
        for idx, (start_f, end_f, title) in enumerate(rows, 1):
            sid = make_chapter_song_id(base_id, idx)
            dur = int(round(end_f - start_f)) if end_f is not None and end_f > start_f else None
            chapters_payload.append(
                {
                    "index": idx,
                    "song_id": sid,
                    "title": title,
                    "artist": artist,
                    "start_time": start_f,
                    "end_time": end_f,
                    "duration": dur,
                    "already_exists": bool(catalog and catalog.has(sid)),
                }
            )
    return {"chapters": chapters_payload}


@app.post("/api/upload-chapters")
def start_chapter_upload(req: ChapterUploadRequest) -> dict[str, Any]:
    """Tải audio 1 lần rồi tách các phân cảnh đã chọn thành từng bài MP3 riêng và upload lên Drive."""
    url = req.url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="Thiếu link nguồn.")
    if not req.chapters:
        raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất 1 bài để tách.")

    chapter_infos: list[ChapterInfo] = []
    for ch in req.chapters:
        if ch.start_time < 0:
            raise HTTPException(status_code=400, detail="Thời điểm bắt đầu không hợp lệ.")
        if ch.end_time is not None and ch.end_time <= ch.start_time:
            raise HTTPException(
                status_code=400,
                detail=f"Thời điểm kết thúc phải lớn hơn thời điểm bắt đầu ở bài '{ch.title}'.",
            )
        chapter_infos.append(
            ChapterInfo(
                index=ch.index,
                title=ch.title.strip() or f"Track {ch.index:02d}",
                artist=ch.artist.strip(),
                start_time=ch.start_time,
                end_time=ch.end_time,
                song_id=ch.song_id.strip(),
            )
        )

    job = UploadJob(
        id=uuid.uuid4().hex[:10],
        url=url,
        message=f"Chuẩn bị tách {len(chapter_infos)} bài...",
    )
    with _jobs_lock:
        _jobs.insert(0, job)
        del _jobs[30:]

    thread = threading.Thread(
        target=_process_chapter_upload_job,
        args=(job, chapter_infos, req.playlist_name),
        daemon=True,
    )
    thread.start()
    return {"jobs": [asdict(job)]}


@app.get("/api/jobs")
def get_jobs() -> dict[str, Any]:
    with _jobs_lock:
        return {"jobs": [asdict(j) for j in _jobs]}


@app.patch("/api/songs/{song_id:path}")
def update_song(song_id: str, body: SongMetadataUpdate) -> dict[str, Any]:
    try:
        _, _, catalog = _ensure_initialized()
        with _state_lock:
            updated = catalog.update_song_metadata(
                song_id,
                title=body.title,
                artist=body.artist,
                thumbnail_url=body.thumbnail_url,
            )
            catalog.save()
            return {"ok": True, "song": updated}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/favorites/{song_id:path}")
def toggle_favorite(song_id: str) -> dict[str, Any]:
    try:
        _, _, catalog = _ensure_initialized()
        with _state_lock:
            is_fav = catalog.toggle_favorite(song_id)
            catalog.save()
            return {"ok": True, "is_favorite": is_fav, "favorites": list(catalog.favorites)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/playlists")
def create_playlist(body: PlaylistCreateRequest) -> dict[str, Any]:
    try:
        _, _, catalog = _ensure_initialized()
        with _state_lock:
            pl = catalog.create_playlist(body.name)
            catalog.save()
            return {"ok": True, "playlist": pl, "playlists": list(catalog.playlists)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.delete("/api/playlists/{playlist_id:path}")
def delete_playlist(playlist_id: str) -> dict[str, Any]:
    try:
        _, _, catalog = _ensure_initialized()
        with _state_lock:
            removed = catalog.delete_playlist(playlist_id)
            if not removed:
                raise HTTPException(status_code=404, detail="Không tìm thấy playlist.")
            catalog.save()
            return {"ok": True, "playlists": list(catalog.playlists)}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/playlists/{playlist_id:path}/songs")
def update_playlist_song(playlist_id: str, body: PlaylistSongRequest) -> dict[str, Any]:
    try:
        _, _, catalog = _ensure_initialized()
        with _state_lock:
            pl = catalog.set_playlist_song(playlist_id, body.song_id, body.present)
            catalog.save()
            return {"ok": True, "playlist": pl, "playlists": list(catalog.playlists)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.delete("/api/songs/{drive_file_id}")
def delete_song(drive_file_id: str) -> dict[str, Any]:
    try:
        _, drive, catalog = _ensure_initialized()
        with _state_lock:
            drive.service.files().update(
                fileId=drive_file_id, body={"trashed": True}
            ).execute()
            catalog.songs = [
                s for s in catalog.songs if s.get("drive_file_id") != drive_file_id
            ]
            catalog._ids = {s["id"] for s in catalog.songs if "id" in s}
            catalog.save()
            return {"ok": True, "total": len(catalog.songs)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/stream/{drive_file_id}")
def stream_audio(drive_file_id: str, request: Request) -> StreamingResponse:
    """Proxy stream audio từ Google Drive với hỗ trợ HTTP Range để tua nhạc mượt."""
    settings, _, _ = _ensure_initialized()
    creds = get_credentials(settings, interactive=False)

    headers = {"Authorization": f"Bearer {creds.token}"}
    range_header = request.headers.get("range")
    if range_header:
        headers["Range"] = range_header

    url = f"https://www.googleapis.com/drive/v3/files/{drive_file_id}?alt=media"
    upstream = requests.get(url, headers=headers, stream=True, timeout=30)

    if upstream.status_code not in (200, 206):
        upstream.close()
        raise HTTPException(
            status_code=upstream.status_code,
            detail=f"Không thể stream file từ Drive (HTTP {upstream.status_code})",
        )

    resp_headers: dict[str, str] = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-cache",
    }
    for h in ("Content-Length", "Content-Range", "Content-Type"):
        if h in upstream.headers:
            resp_headers[h] = upstream.headers[h]
    resp_headers.setdefault("Content-Type", "audio/mpeg")

    def iter_chunks():
        try:
            for chunk in upstream.iter_content(chunk_size=64 * 1024):
                if chunk:
                    yield chunk
        finally:
            upstream.close()

    return StreamingResponse(
        iter_chunks(),
        status_code=upstream.status_code,
        headers=resp_headers,
        media_type=resp_headers["Content-Type"],
    )


def main() -> None:
    global _server_port
    parser = argparse.ArgumentParser(description="BKApexMusic PC Web UI")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    _server_port = args.port
    lan_ip = _detect_lan_ip()
    local_url = f"http://127.0.0.1:{args.port}"
    lan_url = f"http://{lan_ip}:{args.port}"
    log.info(
        "Khởi động BKApexMusic UI v%s tại %s (Điện thoại cùng Wi-Fi: %s)",
        APP_VERSION,
        local_url,
        lan_url,
    )
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(f"{local_url}/?v={APP_VERSION}")).start()

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
